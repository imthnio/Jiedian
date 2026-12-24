"""Tsubasa 协议下载、校验、配置、链接与生命周期回归测试。"""

import hashlib
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

INSTALLER = Path(__file__).resolve().parents[1] / "install.sh"


def between(start, end):
    source = INSTALLER.read_text()
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


def run_sh(script, env=None, stdin_text=""):
    return subprocess.run(
        ["sh", "-c", script],
        input=stdin_text,
        env=env,
        text=True,
        capture_output=True,
        timeout=20,
    )


class TsubasaProtocolTest(unittest.TestCase):
    def test_tsubasa_menu_core_and_udp_port(self):
        menu = between("# ---------- 4. 问：协议 ----------", "# 内存很小的机器上已经有节点了")
        ask = between("ask() {", "\nrand_hex() {")
        script = (
            "step() { :; }\ninfo() { :; }\nwarn() { echo \"WARN $1\"; }\ndie() { echo \"DIE $1\"; exit 1; }\n"
            "_ask_node_name() { NODE_NAME=\"香港$1\"; }\n"
            + ask + "\n" + menu + "\n"
            'printf "PROTO=%s|NAME=%s|NM=%s|CORE=%s\\n" "$PROTO" "$PROTO_NAME" "$_nm_proto" "$CORE"\n'
        )
        res = run_sh(script, stdin_text="11\n")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("PROTO=tsubasa|NAME=Tsubasa|NM=Tsubasa|CORE=tsubasa", res.stdout)

    def test_tsubasa_expect_sum_parses_sha256sums_star_format(self):
        fn = between("_gh_expect_sum() {", "\n# _verify_dl ")
        fake_hash = "87b4f806264790dadaeedad9dcbf9487d030bc99ab29b43a58f0e0d73bc1889b"
        script = (
            "_gh_text() {\n"
            f"  printf '%s *tsubasa-310.34-linux-amd64.tar.gz\\n' '{fake_hash}'\n"
            "  printf 'ce67d244425cf653247c830b78444020f6c2f546644ac5fa487f9588080dbb2a *tsubasa-310.34-linux-arm64.tar.gz\\n'\n"
            "}\n"
            + fn + "\n"
            '_gh_expect_sum "AFK-in-RL/tsubasa" "v310.34" "tsubasa-310.34-linux-amd64.tar.gz"\n'
        )
        res = run_sh(script)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), fake_hash)

    def test_tsubasa_download_verifies_extracts_and_runs_version(self):
        dl_sec = between("# ---------- 下载 Tsubasa 内核（tsubasa-tun） ----------", "\n# ---------- 1. 必须是 root ----------")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg_dir = root / "tsubasa-310.34-linux-amd64"
            pkg_dir.mkdir()
            fake_bin = pkg_dir / "tsubasa-tun"
            fake_bin.write_text("#!/bin/sh\necho 'tsubasa-tun 310.34 (wire protocol 310; go1.27.3 linux/amd64; fec avx2)'\n")
            fake_bin.chmod(0o755)
            tgz = root / "tsubasa-310.34-linux-amd64.tar.gz"
            with tarfile.open(tgz, "w:gz") as tf:
                tf.add(pkg_dir, arcname=pkg_dir.name)
            digest = hashlib.sha256(tgz.read_bytes()).hexdigest()
            dst_bin = root / "installed-tsubasa-tun"
            dl_tmp = root / "dl"
            dl_tmp.mkdir()
            script = (
                "step() { :; }\ninfo() { echo \"INFO $1\"; }\nwarn() { echo \"WARN $1\"; }\n"
                "die() { echo \"DIE $1\" >&2; exit 1; }\n"
                "_gh_prepare() { :; }\n_dns64_off() { :; }\nrecover_disk_space() { :; }\n"
                "_disk_free_mb() { echo 500; }\ndrop_page_cache() { :; }\n"
                "_pace_start() { :; }\n_pace_stop() { :; }\nmark_our_bin() { echo \"MARK $1\"; }\n"
                f"pick_dldir() {{ mkdir -p '{dl_tmp}/run'; echo '{dl_tmp}/run'; }}\n"
                "_latest_tag_raw() { echo 'v310.34'; }\n"
                f"gh_api_dl() {{ cp '{tgz}' \"$3\"; }}\n"
                f"_verify_dl() {{ [ \"$(shasum -a 256 \"$1\" 2>/dev/null | awk '{{print $1}}')\" = '{digest}' ] || [ \"$(sha256sum \"$1\" 2>/dev/null | awk '{{print $1}}')\" = '{digest}' ]; }}\n"
                f"MACH=amd64\nFORCE_DL=0\nTSUBASA_BIN='{dst_bin}'\n"
                + dl_sec + "\n"
                "dl_tsubasa\n"
            )
            res = run_sh(script)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertTrue(dst_bin.exists())
            self.assertIn("MARK tsubasa-tun", res.stdout)
            self.assertIn("Tsubasa 安装成功：v310.34", res.stdout)

    def test_tsubasa_config_and_link_generation(self):
        cfg_sec = between("# ---------- Tsubasa 配置（tsubasa-tun） ----------", "\nelse\n# ---------- Snell 配置（v5 / v6） ----------")
        urlenc = between("_urlenc() {", "\n_node_name() {")
        link_sec = between("  tsubasa)\n    _ts_ip_enc=", "\nesac\n\n# ---------- 14. 保存")
        with tempfile.TemporaryDirectory() as tmp:
            node_dir = Path(tmp) / "node2"
            node_dir.mkdir()
            secret = "0123456789abcdef" * 4
            script = (
                "info() { :; }\ndie() { echo \"DIE $1\" >&2; exit 1; }\n"
                "_v6_listen_ok() { return 0; }\n"
                + urlenc + "\n"
                f"NODE_ID=2\nNODE_DIR='{node_dir}'\nIPVER=4\nPORT=15300\nLINK_IP='1.2.3.4'\nLINK_PORT=15300\n"
                f"TSUBASA_PASS='{secret}'\nNAME_ENC='HK-Tsubasa'\n"
                + cfg_sec + "\n"
                + "case tsubasa in\n" + link_sec + "\nesac\n"
                'printf "LINK=%s\\n" "$LINK"\n'
            )
            res = run_sh(script)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            conf = (node_dir / "config.conf").read_text()
            self.assertIn('mode = "server"', conf)
            self.assertIn('listen = ":15300"', conf)
            self.assertIn('tun = "tsub2"', conf)
            self.assertIn('tun-addr = "10.9.1.1/24"', conf)
            self.assertIn("gateway = true", conf)
            self.assertIn("fec = true", conf)
            self.assertIn("obfs = true", conf)
            self.assertIn("streams = true", conf)
            self.assertIn("multi = true", conf)
            self.assertIn(f'password = "{secret}"', conf)
            self.assertIn(
                f"LINK=tsubasa://{secret}@1.2.3.4:15300?ip=10.9.1.0%2F24&obfs=tls#HK-Tsubasa",
                res.stdout,
            )

    def test_tsubasa_lifecycle_references_present(self):
        src = INSTALLER.read_text()
        self.assertIn('tsubasa) exec "$_ts" -config "$_dir/config.conf" ;;', src)
        self.assertIn("tsubasa-node@.service", src)
        self.assertIn('snell-v5|tsubasa) [ -f "$_d/config.conf" ] ;;', src)
        self.assertIn('tsubasa://*) printf "\\n${C}${B}【1】通用节点链接${N}（粘贴到官方客户端 yamabiko 导入', src)
        self.assertIn("xray|sing-box|hysteria|snell-v5|snell-v6|tsubasa)", src)
        self.assertIn("xray|sing-box|hysteria|snell-server-v5|snell-server-v6|tsubasa-tun)", src)

    def test_ipv6_rebind_and_strip_for_tsubasa(self):
        rebind = between("_ipv6_rebind_nodes() {", "\n_ipv6_persist() {")
        strip = between("_ipv6_strip_links() {", "\n_ipv6_turn_off() {")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nd = root / "1"
            nd.mkdir()
            (nd / "core").write_text("tsubasa\n")
            cfg = nd / "config.conf"
            cfg.write_text('mode = "server"\nlisten = ":15300"\ntun = "tsub1"\npassword = "abc"\n')
            nt = nd / "node.txt"
            nt.write_text("tsubasa://abc@[2001:db8::1]:15300?ip=10.9.0.0%2F24&obfs=tls#HK\n")
            res = run_sh(
                "info() { printf 'INFO %s\\n' \"$1\"; }\n"
                "warn() { printf 'WARN %s\\n' \"$1\"; }\n"
                "_svc_restart() { echo RESTART $1; }\n"
                "wait_for_port() { echo WAIT $1 $2; [ \"$2\" = udp ]; }\n"
                + rebind + "\n" + strip
                + f'\nXRAY_NODES_DIR="{root}"\n_ipv6_rebind_nodes\n_ipv6_strip_links\n'
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("WAIT 15300 udp", res.stdout)
            self.assertIn('listen = "0.0.0.0:15300"', cfg.read_text())
            self.assertNotIn("2001:db8::1", nt.read_text())

    def test_dl_tsubasa_rejects_armv7_before_network_and_bad_sha256(self):
        dl_sec = between("# ---------- 下载 Tsubasa 内核（tsubasa-tun） ----------", "\n# ---------- 1. 必须是 root ----------")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            called = root / "net_called"
            r_arm = run_sh(
                'step() { :; }; info() { :; }; warn() { :; }; die() { echo "DIE $1"; exit 1; }\n'
                f'MACH=armv7; FORCE_DL=1; TSUBASA_BIN="{root}/tsubasa-tun"\n'
                + dl_sec + "\n"
                + f'_latest_tsubasa_ver() {{ echo 1 > "{called}"; echo "1.0.0"; }}\n_dl_tsubasa_inner\n'
            )
            self.assertNotEqual(r_arm.returncode, 0)
            self.assertIn("不支持当前架构", r_arm.stdout)
            self.assertFalse(called.exists(), "should reject unsupported arch before querying network")

            r_bad = run_sh(
                'step() { :; }; info() { :; }; warn() { :; }; die() { echo "DIE $1"; exit 1; }\n'
                f'MACH=amd64; FORCE_DL=1; TSUBASA_BIN="{root}/tsubasa-tun"\n'
                'recover_disk_space() { :; }; _disk_free_mb() { echo 100; }\n'
                f'pick_dldir() {{ mkdir -p "{root}/dl" && echo "{root}/dl"; }}\n'
                'gh_api_dl() { echo bad > "$3"; return 0; }\n'
                '_verify_dl() { return 1; }\n'
                + dl_sec + "\n"
                '_latest_tsubasa_ver() { echo "1.0.0"; }\n_dl_tsubasa_inner\n'
            )
            self.assertNotEqual(r_bad.returncode, 0)
            self.assertIn("校验没通过", r_bad.stdout)
            self.assertFalse((root / "tsubasa-tun").exists())


if __name__ == "__main__":
    unittest.main()
