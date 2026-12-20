"""入口完整性、失败回滚和监听检查的回归测试。"""
import hashlib
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_expire import between

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / 'install.sh').read_text()


def run_shell(script):
    return subprocess.run(['sh', '-c', script], capture_output=True, text=True, timeout=15)


class AuditTest(unittest.TestCase):
    def test_bootstrap_digest_matches_installer(self):
        command = (ROOT / 'README.md').read_text().split('```bash\n')[1].splitlines()[0]
        self.assertIn(hashlib.sha256(SCRIPT.encode()).hexdigest(), command)
        self.assertIn("mktemp -d", command)
        self.assertNotIn("VPS-dajianjiedian", command + SCRIPT)

    def test_scoped_addresses_keep_local_port(self):
        code = (between('port_in_use() {', '\n# 别的 Hysteria2')
                + between('wait_for_port() {', '\n# ---------- 防火墙')
                + between('_hy_hop_busy() {', '\n_hy_collect_hop_ports() {'))
        for tool, line in [('ss', 'udp UNCONN 0 0 [fe80::1%eth0]:20007 *:443'),
                           ('netstat', 'udp6 0 0 fe80::1%eth0:20007 :::443')]:
            with tempfile.TemporaryDirectory() as d:
                for cmd in ('awk', 'sleep'):
                    (Path(d) / cmd).symlink_to(shutil.which(cmd))
                result = run_shell(code + f'\nPATH={d}\n{tool}() {{ echo "{line}"; }}\n'
                                   'port_in_use 20007 udp && ! port_in_use 443 udp && '
                                   'wait_for_port 20007 udp 1 && _hy_hop_busy 20000 20100')
                self.assertEqual(result.stdout.strip(), '20007', result.stderr)

    def test_upgrade_rolls_back_if_udp_is_missing(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            node = root / 'nodes/1'
            node.mkdir(parents=True)
            (node / 'core').write_text('xray\n')
            (node / 'fw_info').write_text('443 tcp 0 0 1 4\n443 udp 0 0 1 4\n443 tcp 0 0 1 6\n443 udp 0 0 1 6\n')
            (root / 'our_bins').write_text('xray\n')
            binary = root / 'xray'
            binary.write_text('#!/bin/sh\necho 1.0.0\n')
            binary.chmod(0o755)
            funcs = (between('_node_port() {', '\n_ver_num() {')
                     + between('_ver_num() {', '\n# _latest_tag_web ')
                     + between('_ver_gt() {', '\n# ---------- U. 更新模式'))
            script = funcs.replace('/etc/xray-node', d) + f"""
XRAY_BIN={binary}
info() {{ echo "$1"; }}
step() {{ :; }}
warn() {{ echo "$1"; }}
die() {{ echo "$1"; exit 1; }}
_gh_prepare() {{ :; }}
_dns64_off() {{ :; }}
_latest_tag() {{ echo 2.0.0; }}
_cp_bin() {{ cp "$1" "$2"; }}
dl_xray() {{ echo new > "$XRAY_BIN"; }}
_svc_restart() {{ :; }}
sleep() {{ :; }}
wait_for_port() {{ echo "check $2"; [ "$2" = tcp ] || grep -q 1.0.0 "$XRAY_BIN"; }}
_update_one_core xray
"""
            result = run_shell(script)
            self.assertIn("已回滚", result.stdout, result.stderr + result.stdout)
            self.assertIn("1.0.0", binary.read_text())
            self.assertEqual(result.stdout.count('check udp'), 2)
            self.assertEqual(result.stdout.count('check tcp'), 2)

    def test_dns_backup_failure_does_not_change_link_or_target(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d) / 'resolv.conf'
            target = Path(d) / 'stub'
            target.write_text('original\n')
            r.symlink_to(target)
            script = between('_resolv_restore() {', '\n_sha256_of() {').replace('/etc/resolv.conf', str(r))
            result = run_shell(script + """
warn() { echo "$1"; }
_dns_broken() { return 0; }
_has_ipv4_default() { return 0; }
cp() { return 1; }
_dns_fix_broken
""")
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(r.is_symlink())
            self.assertEqual(target.read_text(), 'original\n')

    def test_dns_failed_change_removes_new_file_and_preserves_head(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d) / 'resolv.conf'
            head = Path(str(r) + '.head')
            head.write_text('search lan\n')
            script = between('_resolv_restore() {', '\n_sha256_of() {').replace('/etc/resolv.conf', str(r))
            for ok in (0, 1):
                broken = f"test ! -s {r}" if ok else "return 0"
                run_shell(script + f"""
warn() {{ :; }}
info() {{ :; }}
dhcpcd() {{ :; }}
_dns_broken() {{ {broken}; }}
_has_ipv4_default() {{ return 0; }}
_dns_fix_broken
""")
                self.assertEqual(r.exists(), bool(ok))
                self.assertEqual(head.read_text(), 'search lan\n')

    def test_verification_fails_closed(self):
        for want, have in [('', ''), ('a'*64, ''), ('a'*64, 'b'*64), ('a'*64, 'a'*64)]:
            with tempfile.TemporaryDirectory() as d:
                p = Path(d) / 'download'
                p.write_text('fixture')
                result = run_shell(between('_verify_dl() {', '\n# 全部路都不通') + f"""
warn() {{ :; }}
err() {{ :; }}
info() {{ :; }}
_gh_expect_sum() {{ echo '{want}'; }}
_sha256_of() {{ echo '{have}'; }}
_verify_dl '{p}' repo tag asset
""")
                expected = bool(want and want == have)
                self.assertEqual(result.returncode == 0, expected)
                self.assertEqual(p.exists(), expected)

    def test_digest_source_is_independent_of_mirror(self):
        code = between('_gh_text() {', '\n# _gh_expect_sum ')
        result = run_shell(code + """
_gh_get() { echo untrusted > "$2"; }
_http_body() { return 1; }
_gh_text https://api.github.com/repos/example
""")
        self.assertNotIn('untrusted', result.stdout)

    def test_package_failure_keeps_failure_status(self):
        script = between('_dep_fail() {', '\nif _have_curl; then')
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'apt-get').symlink_to(shutil.which('false') or '/bin/false')
            result = run_shell(script + f"""
PATH="{d}:$PATH"
warn() {{ echo "$1"; }}
_apt_do() {{ return 1; }}
_pkg_add install unzip
""")
        self.assertIn("没成功", result.stdout, result.stderr)
        self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_cleanup_never_globs_over_other_downloads(self):
        self.assertFalse(re.findall(r'rm -rf [^\n]*xray-node-dl\.\*', SCRIPT))
        self.assertFalse(re.findall(r'/tmp/xray-[\w-]+\.\$\$', SCRIPT))


if __name__ == '__main__':
    unittest.main()
