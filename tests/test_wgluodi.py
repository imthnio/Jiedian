"""和 VPS-WireGuard-luodi（wg-luodi）配合的几处接线：节点启动前叫一声 wg-luodi hook，没装就跳过。"""
import unittest
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parent.parent / "install.sh").read_text(encoding="utf-8")


def between(start, end):
    i = SCRIPT.index(start)
    return SCRIPT[i:SCRIPT.index(end, i)]


class WgLuodiWiringTest(unittest.TestCase):
    def test_openrc_and_nohup_call_hook_only_if_installed(self):
        svc = between("_svc_install() {", "\n_svc_restart() {")
        self.assertIn("[ -x /usr/local/bin/wg-luodi ] && /usr/local/bin/wg-luodi hook ${_si_id} >/dev/null 2>&1 || true\n", svc)
        self.assertIn('[ -x /usr/local/bin/wg-luodi ] && /usr/local/bin/wg-luodi hook "$_si_id" >/dev/null 2>&1 || true\n', svc)
        # systemd 模板不写死：wg-luodi 自己装 drop-in，没装 wg-luodi 的机器日志里不会出现找不到程序的报错
        self.assertNotIn("wg-luodi hook %i", svc)

    def test_link_port_written_before_service(self):
        i = SCRIPT.index('echo "$LINK_PORT" > "$NODE_DIR/link_port"')
        self.assertLess(SCRIPT.index('echo "$CORE" > "$NODE_DIR/core"'), i)
        self.assertLess(i, SCRIPT.index('step "[服务] 设置开机自启…"'))

    def test_port_notice_reads_state_safely(self):
        self.assertIn("if [ -r /etc/wg-luodi/state ]; then", SCRIPT)

    def test_hy_local_ips_and_v6_listen_exclude_wg_luodi_and_tsub(self):
        import os, subprocess, tempfile
        fns = between("_valid_ip() {", "\n# ---------- 下载工具 ----------") + "\n" + between("_hy_local_ipv4() {", "\n# 这个端口现在有没有程序")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            b = root / "bin"
            b.mkdir()
            (b / "ip").write_text(
                '#!/bin/sh\n'
                'if [ "$1" = "-4" ]; then\n'
                '  echo "2: wg-luodi    inet 172.16.0.2/32 scope global wg-luodi"\n'
                '  echo "3: tsub0       inet 10.9.1.1/24 scope global tsub0"\n'
                'else\n'
                '  echo "2: wg-luodi    inet6 2606:4700::1/128 scope global"\n'
                '  echo "3: tsub1       inet6 2001:db8:9::1/64 scope global"\n'
                'fi\n'
            )
            (b / "ip").chmod(0o755)
            r4 = subprocess.run(["sh", "-c", f'PATH="{b}:$PATH"\n{fns}\n_hy_local_ipv4\n'], text=True, capture_output=True)
            self.assertNotEqual(r4.returncode, 0, r4.stdout)
            r6 = subprocess.run(["sh", "-c", f'PATH="{b}:$PATH"\n{fns}\n_hy_local_ipv6\n'], text=True, capture_output=True)
            self.assertNotEqual(r6.returncode, 0, r6.stdout)
            if_inet6 = root / "if_inet6"
            if_inet6.write_text("20010db8000000000000000000000001 03 40 00 80 tsub0\n26064700000000000000000000000001 02 80 00 80 wg-luodi\n")
            patched = fns.replace("/proc/net/if_inet6", str(if_inet6))
            rv = subprocess.run(["sh", "-c", f'{patched}\n_v6_listen_ok\n'], text=True, capture_output=True)
            self.assertNotEqual(rv.returncode, 0)


if __name__ == "__main__":
    unittest.main()
