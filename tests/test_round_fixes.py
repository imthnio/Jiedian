"""审查中发现的问题的回归测试：直接跑 install.sh 里抽出来的函数，不需要 root。"""

import base64
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


INSTALLER = Path(__file__).resolve().parents[1] / "install.sh"


def between(start, end):
    source = INSTALLER.read_text()
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


def run_sh(script, env=None):
    return subprocess.run(["sh", "-c", script], text=True, capture_output=True, env=env, timeout=20)


class GetIpChoiceTest(unittest.TestCase):
    def run_get(self, version, ip_stub, curl_ip="198.51.100.99"):
        script = (
            "ip() {\n" + ip_stub + "\n}\n"
            "curl() { printf '%s\\n' '" + curl_ip + "'; }\n"
            + between("get_ip() {", "\n# gh_api_dl ")
            + "\nget_ip " + version + "\n"
        )
        return run_sh(script)

    def test_public_address_after_private_one_on_same_nic(self):
        result = self.run_get("4", '''
            case "$*" in
              "-4 route show default table main") echo "default via 10.0.0.1 dev eth0";;
              "-4 -o addr show dev eth0 scope global")
                echo "2: eth0 inet 10.0.0.5/24 scope global eth0"
                echo "2: eth0 inet 203.0.113.20/24 scope global secondary eth0";;
              *) return 1;;
            esac''')
        self.assertEqual(result.stdout.strip(), "203.0.113.20", result.stderr)

    def test_ipv6_temporary_and_ula_addresses_are_skipped(self):
        result = self.run_get("6", '''
            case "$*" in
              "-6 route show default table main") echo "default via fe80::1 dev eth0";;
              "-6 -o addr show dev eth0 scope global")
                echo "2: eth0 inet6 2001:db8::aaaa/64 scope global temporary dynamic"
                echo "2: eth0 inet6 fd00::5/64 scope global"
                echo "2: eth0 inet6 2001:db8::10/64 scope global dynamic mngtmpaddr";;
              *) return 1;;
            esac''', curl_ip="2001:db8::aaaa")
        self.assertEqual(result.stdout.strip(), "2001:db8::10", result.stderr)


class SaveFirewallTest(unittest.TestCase):
    def test_ufw_or_firewalld_never_pulls_in_iptables_persistent(self):
        body = between("_save_fw() {", "\n# _fw_allow ")
        for tool in ("ufw", "firewall-cmd"):
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                bindir = root / "bin"
                bindir.mkdir()
                log = root / "log"
                for name in (tool, "iptables-save", "apt-get"):
                    stub = bindir / name
                    stub.write_text(f"#!/bin/sh\necho {name} \"$@\" >> {log}\n")
                    stub.chmod(0o755)
                script = (
                    "LOW_MEM=0\n"
                    "warn() { echo \"WARN $1\"; }\ninfo() { echo \"INFO $1\"; }\n"
                    "_apt_do() { echo apt_do \"$@\" >> " + str(log) + "; return 0; }\n"
                    "_save_fw_light() { echo LIGHT; return 0; }\n"
                    + body + "\n_save_fw 4\n"
                )
                env = dict(os.environ, PATH=f"{bindir}:/usr/bin:/bin")
                result = run_sh(script, env)
                logged = log.read_text() if log.exists() else ""
                self.assertIn("LIGHT", result.stdout, tool)
                self.assertNotIn("iptables-persistent", logged, tool)

    def test_plain_iptables_still_uses_iptables_persistent(self):
        body = between("_save_fw() {", "\n# _fw_allow ")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bindir = root / "bin"
            bindir.mkdir()
            log = root / "log"
            for name in ("iptables-save", "apt-get"):
                stub = bindir / name
                stub.write_text("#!/bin/sh\nexit 0\n")
                stub.chmod(0o755)
            script = (
                "LOW_MEM=0\nwarn() { :; }\ninfo() { :; }\n"
                "_apt_do() { echo \"$@\" >> " + str(log) + "; return 0; }\n"
                "_save_fw_light() { echo LIGHT; }\n" + body + "\n_save_fw 4\n"
            )
            # 故意不把 /usr/sbin 放进来：真机上的 ufw / netfilter-persistent 不能影响结果
            env = dict(os.environ, PATH=f"{bindir}:/usr/bin:/bin")
            if any(Path(d, n).exists() for d in ("/usr/bin", "/bin") for n in ("ufw", "firewall-cmd", "netfilter-persistent")):
                self.skipTest("host has ufw/firewalld/netfilter-persistent in /usr/bin")
            run_sh(script, env)
            self.assertIn("iptables-persistent", log.read_text())


class LatestTagFallbackTest(unittest.TestCase):
    def test_api_failure_falls_back_to_release_redirect(self):
        script = (
            "_http_body() { return 22; }\n"
            "curl() { printf '%s' 'https://github.com/SagerNet/sing-box/releases/tag/v1.99.3'; }\n"
            + between("_latest_tag_web() {", "\n# ---------- 小内存机器")
            + "\n_latest_tag SagerNet/sing-box\n"
        )
        result = run_sh(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "1.99.3")

    def test_redirect_to_non_tag_page_fails(self):
        script = (
            "_http_body() { return 22; }\n"
            "curl() { printf '%s' 'https://github.com/login'; }\n"
            + between("_latest_tag_web() {", "\n# ---------- 小内存机器")
            + "\n_latest_tag SagerNet/sing-box\n"
        )
        result = run_sh(script)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")


class ShadowsocksKeyTest(unittest.TestCase):
    def test_fallback_key_without_openssl_is_16_bytes(self):
        source = INSTALLER.read_text()
        line = next(l for l in source.splitlines() if l.strip().startswith("SS_PASS=$(head -c 16"))
        for _ in range(20):
            result = run_sh(line.strip() + '\nprintf "%s" "$SS_PASS"\n', dict(os.environ, LC_ALL="C.UTF-8"))
            self.assertEqual(len(base64.b64decode(result.stdout)), 16, result.stdout)


class UninstallNoteTest(unittest.TestCase):
    def test_uninstall_mentions_ipv6_that_stays_off(self):
        body = between("_uninstall_all() {", "\necho \"==================== 节点管理")
        self.assertIn("99-xray-node-ipv6.conf", body)
        self.assertIn("开启 IPv6", body)


class HysteriaVersionFallbackTest(unittest.TestCase):
    def test_hysteria_version_survives_api_rate_limit(self):
        for redirect in ("https://github.com/apernet/hysteria/releases/tag/app/v2.12.3",
                         "https://github.com/apernet/hysteria/releases/tag/app%2Fv2.12.3"):
            script = (
                "_http_body() { return 22; }\n"
                "curl() { printf '%s' '" + redirect + "'; }\n"
                + between("_latest_tag_web() {", "\n_latest_tag() {")
                + between("_latest_hysteria_ver() {", "\n_hysteria_local_ver() {")
                + "\n_latest_hysteria_ver\n"
            )
            result = run_sh(script)
            self.assertEqual(result.stdout, "2.12.3", result.stderr)


class ExpireBinsCleanupTest(unittest.TestCase):
    def run_drop(self, with_node):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bindir = root / "bin"; bindir.mkdir()
            nodes = root / "nodes"; nodes.mkdir()
            if with_node:
                (nodes / "1").mkdir()
            for name in ("xray-node-expire", "xray-node-run", "xray-node-expire-loop", "jiedian-other"):
                (bindir / name).write_text("x")
            script = between("_drop_expire_bins_if_unused() {", "\narm_expire_watch() {") + "\n_drop_expire_bins_if_unused\n"
            run_sh(script, dict(os.environ, XRAY_NODE_DIR=str(nodes), XRAY_BIN_DIR=str(bindir)))
            return sorted(p.name for p in bindir.iterdir())

    def test_removed_when_no_nodes(self):
        self.assertEqual(self.run_drop(False), ["jiedian-other"])

    def test_kept_when_a_node_exists(self):
        self.assertEqual(len(self.run_drop(True)), 4)

    def test_other_helper_bins_are_removed_too(self):
        # 巡检、设备数限制、端口跳跃、回程路由的小程序也是没装节点前就写出来的
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bindir = root / "bin"; bindir.mkdir()
            nodes = root / "nodes"; nodes.mkdir()
            for name in ("xray-node-watch", "xray-node-limit", "xray-node-hop", "xray-node-route", "xray", "gl"):
                (bindir / name).write_text("x")
            script = between("_drop_expire_bins_if_unused() {", "\narm_expire_watch() {") + "\n_drop_expire_bins_if_unused\n"
            run_sh(script, dict(os.environ, XRAY_NODE_DIR=str(nodes), XRAY_BIN_DIR=str(bindir)))
            self.assertEqual(sorted(p.name for p in bindir.iterdir()), ["gl", "xray"])


class HelperBinsAtomicWriteTest(unittest.TestCase):
    """后台每分钟会跑的小程序，重写时先写临时文件再换上去，不能就地覆盖正在跑的脚本。"""

    def test_no_helper_is_overwritten_in_place(self):
        source = (Path(__file__).resolve().parents[1] / "install.sh").read_text()
        for name in ("xray-node-hop", "xray-node-expire", "xray-node-run", "xray-node-expire-loop",
                     "xray-node-route", "xray-node-watch", "xray-node-limit"):
            # 只看写小程序本身的那一句（<<'XXEOF'），init.d / cron 里同名的服务文件不算
            self.assertFalse('/' + name + '" <<\'' in source, name)
            self.assertTrue('/' + name + '.tmp" <<\'' in source, name)

    def test_bins_are_complete_and_no_tmp_left(self):
        with tempfile.TemporaryDirectory() as temp:
            bindir = Path(temp) / "bin"
            script = (
                between("install_hop_bin() {", "\n# ---------- 回程路由小程序")
                + between("install_expire_bins() {", "\n# 让系统每分钟自动跑一次到点检查")
                + "\ninstall_hop_bin && install_expire_bins && echo WROTE\n"
            )
            result = run_sh(script, dict(os.environ, XRAY_BIN_DIR=str(bindir)))
            self.assertIn("WROTE", result.stdout, result.stdout + result.stderr)
            names = sorted(p.name for p in bindir.iterdir())
            self.assertEqual(names, ["xray-node-expire", "xray-node-expire-loop", "xray-node-hop", "xray-node-run"])
            self.assertEqual((bindir / "xray-node-run").stat().st_mode & 0o777, 0o755)
            self.assertEqual((bindir / "xray-node-hop").stat().st_mode & 0o777, 0o700)
            for name in names:
                subprocess.run(["sh", "-n", str(bindir / name)], check=True)


class DualLinkHeaderTest(unittest.TestCase):
    def test_ipv6_strip_also_fixes_the_two_line_header(self):
        with tempfile.TemporaryDirectory() as temp:
            node = Path(temp) / "1"
            node.mkdir()
            (node / "node.txt").write_text(
                " 你的节点（两行是同一个节点：第一行用 IPv4，第二行用 IPv6。不确定就复制第一行）\n"
                "hysteria2://p@203.0.113.2:443/?insecure=1#xray-node\n"
                "hysteria2://p@[2001:db8::2]:443/?insecure=1#xray-node\n"
            )
            script = between("_ipv6_strip_links() {", "\n_ipv6_turn_off() {") + "\n_ipv6_strip_links\n"
            run_sh(script, dict(os.environ, XRAY_NODES_DIR=temp))
            text = (node / "node.txt").read_text()
            self.assertNotIn("两行", text)
            self.assertNotIn("[2001:db8::2]", text)
            self.assertIn("203.0.113.2:443", text)


class PortRetryTest(unittest.TestCase):
    def run_block(self, answers):
        block = between("_port_try=0\n", 'info "端口：$PORT"')
        script = (
            "warn() { echo \"WARN $1\"; }\nerr() { echo \"ERR $1\"; }\ndie() { err \"$1\"; exit 1; }\n"
            + between("ask() {", "\nrand_hex() {")
            + "\nport_in_use() { [ \"$1\" = 8443 ]; }\n_PORT_PROTO=tcp\n_DEF_PORT=30000\n"
            + block + "\necho \"PORT=$PORT\"\n"
        )
        return subprocess.run(["sh", "-c", script], input=answers, text=True, capture_output=True, timeout=10)

    def test_busy_port_is_asked_again(self):
        result = self.run_block("8443\n\n")
        self.assertIn("WARN 端口 8443/TCP 已被其他程序占用", result.stdout)
        self.assertIn("30000（这个是空闲的）", result.stdout)
        self.assertIn("PORT=30000", result.stdout)

    def test_gives_up_after_three_busy_answers(self):
        result = self.run_block("8443\n8443\n8443\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ERR 端口 8443/TCP 已被其他程序占用", result.stdout)


class NftDropChainTest(unittest.TestCase):
    RULESET = """table ip filter {
\tchain INPUT {
\t\ttype filter hook input priority filter; policy drop;
\t}
}
table inet firewalld {
\tchain filter_INPUT {
\t\ttype filter hook input priority filter + 10; policy accept;
\t}
}
table inet my_fw {
\tchain input {
\t\ttype filter hook input priority filter; policy drop;
\t\tct state established,related accept
\t}
\tchain forward {
\t\ttype filter hook forward priority filter; policy drop;
\t}
}
"""

    def test_only_native_drop_input_chains_are_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            nft = Path(temp) / "nft"
            (Path(temp) / "ruleset").write_text(self.RULESET)
            nft.write_text(f"#!/bin/sh\ncat {temp}/ruleset\n")
            nft.chmod(0o755)
            script = between("_nft_drop_chains() {", "\n_set_expire_choice() {") + "\n_nft_drop_chains\n"
            result = run_sh(script, dict(os.environ, PATH=f"{temp}:/usr/bin:/bin"))
            self.assertEqual(result.stdout.strip().splitlines(), ["inet my_fw input"])


class NatPrivateNicTest(GetIpChoiceTest):
    def test_private_only_nic_uses_egress_address(self):
        result = self.run_get("4", '''
            case "$*" in
              "-4 route show default table main") echo "default via 10.55.0.1 dev eth0";;
              "-4 -o addr show dev eth0 scope global") echo "2: eth0 inet 10.55.0.2/24 scope global eth0";;
              *) return 1;;
            esac''')
        self.assertEqual(result.stdout.strip(), "198.51.100.99", result.stderr)


class Ipv6OnlyTest(unittest.TestCase):
    def hint(self, v4_route):
        script = (
            "ip() { case \"$*\" in \"-4 route show default\") printf '%s' '" + v4_route + "';; esac; }\n"
            + between("# 有没有 IPv4 默认路由", "\n# 临时换 DNS")
            + "\n"
            + between("_gh_hint() {", "\n# 下载的安装包")
            + "\nprintf '[%s]' \"$(_gh_hint)\"\n"
        )
        return run_sh(script).stdout

    def test_hint_only_without_ipv4_route(self):
        hint = self.hint("")
        self.assertIn("GitHub 只有 IPv4", hint)
        self.assertIn("IPv6 镜像和公共 NAT64", hint)
        self.assertIn("WARP", hint)
        self.assertEqual(self.hint("default via 203.0.113.1 dev eth0"), "[]")

    def test_download_errors_carry_hint(self):
        source = INSTALLER.read_text()
        for core in ("Xray", "sing-box", "Hysteria2"):
            self.assertIn(core + ' 下载失败：到 GitHub 的网络不稳定，稍等几分钟后重跑脚本试试$(_gh_hint)', source)

    def test_ipv6_default_when_no_ipv4_route(self):
        block = between("_ipdef=1\n", 'ask "请选择" "$_ipdef" _ipver')
        self.assertIn('ip -4 route show default', block)
        self.assertIn('_ipdef=2', block)

    def test_unzip_only_needed_for_download(self):
        body = between("_dl_xray_inner() {", "\n}\n")
        self.assertLess(body.index('Xray 已存在，直接用现有的'), body.index("_ensure_unzip"))


class MigrationHelperTest(unittest.TestCase):
    def test_helpers_refreshed_right_after_migration(self):
        block = between('info "迁移完成：老节点已转为节点 1', "# ---------- 2d.")
        self.assertIn("write_helper_cmds", block.split("else", 1)[0])


class RealityFingerprintTest(unittest.TestCase):
    def run_ask(self, answers, od_stub=""):
        script = (
            "warn() { echo \"WARN $1\"; }\ninfo() { :; }\ndie() { echo \"DIE $1\"; exit 1; }\n"
            + od_stub
            + between("ask() {", "\nrand_hex() {") + "\n"
            + between("_reality_rand_fp() {", "\n# 写 Hysteria2 的配置文件")
            + "\n_reality_ask_fp\necho \"FP=$REALITY_FP\"\n"
        )
        return subprocess.run(["sh", "-c", script], input=answers, text=True, capture_output=True, timeout=10)

    def test_default_is_random_from_three(self):
        seen = set()
        for _ in range(30):
            out = self.run_ask("\n").stdout
            seen.add(out.strip().rsplit(": ", 1)[-1])
        self.assertTrue(seen <= {"FP=chrome", "FP=firefox", "FP=safari"}, seen)
        self.assertGreater(len(seen), 1)

    def test_fixed_choices_and_retry(self):
        self.assertIn("FP=chrome", self.run_ask("2\n").stdout)
        self.assertIn("FP=safari", self.run_ask("3\n").stdout)
        out = self.run_ask("9\n4\n").stdout
        self.assertIn("WARN 没有这个选项", out)
        self.assertIn("FP=firefox", out)

    def test_random_falls_back_to_chrome_without_od(self):
        out = self.run_ask("1\n", "od() { return 1; }\n").stdout
        self.assertIn("FP=chrome", out)

    def test_links_never_have_empty_fp(self):
        source = INSTALLER.read_text()
        self.assertNotIn("sort -R", source)
        self.assertNotIn("&fp=${REALITY_FP}&", source)
        self.assertEqual(source.count("&fp=${REALITY_FP:-chrome}&"), 3)


class Hy2DomainTest(unittest.TestCase):
    def run_ask(self, answer, busy=""):
        script = (
            "warn() { echo \"WARN $1\"; }\ninfo() { echo \"INFO $1\"; }\ndie() { echo \"DIE $1\"; exit 1; }\n"
            + between("ask() {", "\nrand_hex() {") + "\n"
            + "port_in_use() { case \" " + busy + " \" in *\" $1 \"*) return 0 ;; esac; return 1; }\n"
            + between("_valid_host() {", "\n_resolve_host() {")
            + between("_hy_ask_domain() {", "\n# REALITY 客户端指纹")
            + "\n_hy_ask_domain\necho \"D=$HY2_DOMAIN T=$HY2_ACME_TYPE H=$HY2_CERT_HOST\"\n"
        )
        result = subprocess.run(["sh", "-c", script], input=answer, text=True, capture_output=True, timeout=10)
        return result.stdout.strip().splitlines()[-1], result.stdout

    def test_no_domain_uses_default_self_signed(self):
        self.assertEqual(self.run_ask("\n")[0], "D= T= H=deb.debian.org")

    def test_domain_always_tries_acme_without_dns_precheck(self):
        # 不管解析到哪（CDN、NAT），都直接去申请；URL 形式也认
        self.assertEqual(self.run_ask("https://My.Example.org/\n")[0],
                         "D=my.example.org T=http H=my.example.org")
        self.assertEqual(self.run_ask("my.example.org\n", "80")[0],
                         "D=my.example.org T=tls H=my.example.org")

    def test_ports_busy_falls_back_to_self_signed_for_that_domain(self):
        last, out = self.run_ask("my.example.org\n", "80 443")
        self.assertEqual(last, "D= T= H=my.example.org")
        self.assertIn("WARN 这台机器的 TCP 80 和 443 都被别的程序占着", out)

    def test_not_a_domain(self):
        for bad in ("abc\n", "1.2.3.4\n", "-bad.com\n", "bad-.com\n"):
            last, out = self.run_ask(bad)
            self.assertEqual(last, "D= T= H=deb.debian.org", bad)
            self.assertIn("不像域名", out, bad)

    def test_self_signed_cert_and_sni_follow_domain(self):
        source = INSTALLER.read_text()
        self.assertIn('cert --host "$HY2_CERT_HOST"', source)
        self.assertIn("HY2_SNI=${HY2_DOMAIN:-$HY2_CERT_HOST}", source)


class Hy2AcmeShTest(unittest.TestCase):
    """acme.sh 申请 / 续期：续期只能用 --renew（沿用私钥），公钥指纹不变。用假的 acme.sh，不联网。"""

    STUBS = 'info() { echo "INFO $1"; }\nwarn() { echo "WARN $1"; }\n_pkg_add() { echo "PKG $*"; }\n_log() { echo "LOG $1"; }\n'

    def make_cert(self, d, name):
        # 固定一把 EC 私钥，每次签一张新证书：模拟“续期证书变了，私钥没变”
        key = os.path.join(d, "fixed.key")
        if not os.path.exists(key):
            subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", key], check=True,
                           capture_output=True)
        out = os.path.join(d, name)
        subprocess.run(["openssl", "req", "-x509", "-new", "-key", key, "-out", out, "-days", "90",
                        "-subj", "/CN=hy2.example.org"], check=True, capture_output=True)
        return key, out

    def fake_acmesh(self, home, log, rc=0, cert_days=90):
        # 假 acme.sh：记下参数；--issue / --renew 时往 <域名>_ecc 里放证书
        script = f"""#!/bin/sh
echo "$*" >> {log}
[ {rc} = 0 ] || exit {rc}
dom=""; prev=""
for a in "$@"; do [ "$prev" = "-d" ] && dom="$a"; prev="$a"; done
mkdir -p {home}/"$dom"_ecc
cp {home}/../fixed.key {home}/"$dom"_ecc/"$dom".key
openssl req -x509 -new -key {home}/../fixed.key -out {home}/"$dom"_ecc/fullchain.cer -days {cert_days} -subj /CN="$dom" 2>/dev/null
"""
        path = os.path.join(home, "acme.sh")
        Path(path).write_text(script)
        os.chmod(path, 0o755)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.home = os.path.join(self.d, "home")
        self.nodes = os.path.join(self.d, "nodes")
        os.makedirs(self.home)
        os.makedirs(os.path.join(self.nodes, "1"))
        self.log = os.path.join(self.d, "calls")
        self.make_cert(self.d, "dummy.pem")

    def tearDown(self):
        self.tmp.cleanup()

    def issue(self, rc=0):
        self.fake_acmesh(self.home, self.log, rc)
        script = (self.STUBS + between("_sha256_of() {", "\n# _gh_get ") + "\n"
                  + between("_timeout_cmd() {", "\n_apt_do() {") + "\n"
                  + between("_hy_acmesh_issue() {", "\n# 写 Hysteria2 的配置文件")
                  + "\n_hy_acmesh_get() { return 0; }\n"
                  + f"ACMESH_HOME={self.home} NODE_DIR={self.nodes}/1 HY2_DOMAIN=hy2.example.org HY2_ACME_TYPE=http\n"
                  + "_hy_acmesh_issue; echo \"RC=$? PUB=$HY2_PUBPIN\"\n")
        return run_sh(script).stdout

    def watch(self, body, window=2764800):
        script = (self.STUBS + between("_acmesh_deploy() {", "\n_acme_tick() {") + "\n"
                  + f"NODES_DIR={self.nodes} ACMESH_HOME={self.home} ACME_WINDOW={window}\n" + body)
        return run_sh(script).stdout

    def pubpin(self, cert):
        pub = subprocess.run(["openssl", "x509", "-in", cert, "-pubkey", "-noout"], capture_output=True, check=True).stdout
        der = subprocess.run(["openssl", "pkey", "-pubin", "-outform", "der"], input=pub, capture_output=True,
                             check=True).stdout
        import hashlib
        return hashlib.sha256(der).hexdigest().upper()

    def test_issue_deploys_cert_and_pubkey_pin(self):
        out = self.issue()
        node = os.path.join(self.nodes, "1")
        self.assertIn("RC=0", out)
        self.assertEqual(Path(node, "acme_sh").read_text().strip(), "hy2.example.org")
        pin = self.pubpin(os.path.join(node, "cert.pem"))
        self.assertIn(f"PUB={pin}", out)
        self.assertEqual(Path(node, "pubpin").read_text().strip(), pin)
        calls = Path(self.log).read_text()
        self.assertIn("--issue -d hy2.example.org --server letsencrypt --keylength ec-256 --standalone --httpport 80", calls)

    def test_issue_failure_keeps_self_signed(self):
        node = os.path.join(self.nodes, "1")
        Path(node, "cert.pem").write_text("SELF")
        out = self.issue(rc=1)
        self.assertIn("RC=1", out)
        self.assertFalse(os.path.exists(os.path.join(node, "acme_sh")))
        self.assertEqual(Path(node, "cert.pem").read_text(), "SELF")

    def test_renew_uses_renew_not_issue_and_keeps_pubkey(self):
        self.issue()
        node = os.path.join(self.nodes, "1")
        before_pin = self.pubpin(os.path.join(node, "cert.pem"))
        before_cert = Path(node, "cert.pem").read_text()
        Path(self.log).write_text("")
        # 证书剩 90 天，窗口设成 100 天：要续期
        out = self.watch("_acmesh_renew 1; echo RC=$?\n", window=100 * 86400)
        self.assertIn("RC=0", out)
        calls = Path(self.log).read_text()
        self.assertIn("--renew -d hy2.example.org --ecc --force", calls)
        self.assertNotIn("--issue", calls)
        self.assertNotIn("always-force-new-domain-key", calls)
        self.assertNotEqual(Path(node, "cert.pem").read_text(), before_cert)
        self.assertEqual(self.pubpin(os.path.join(node, "cert.pem")), before_pin)

    def test_fresh_cert_is_copied_without_renewing(self):
        self.issue()
        Path(self.log).write_text("")
        out = self.watch("_acmesh_renew 1; echo RC=$?\n")
        self.assertIn("RC=0", out)
        self.assertEqual(Path(self.log).read_text(), "")

    def test_forget_keeps_domain_used_by_other_node(self):
        self.issue()
        os.makedirs(os.path.join(self.nodes, "2"))
        Path(self.nodes, "2", "acme_sh").write_text("hy2.example.org\n")
        ecc = os.path.join(self.home, "hy2.example.org_ecc")
        self.watch("_acmesh_forget 1\n")
        self.assertTrue(os.path.isdir(ecc))
        subprocess.run(["rm", "-rf", os.path.join(self.nodes, "2")])
        self.watch("_acmesh_forget 1\n")
        self.assertFalse(os.path.isdir(ecc))

    def test_static_wiring(self):
        source = INSTALLER.read_text()
        write_cfg = between("_hy_write_config() {", "\n_hy_listen_for() {")
        self.assertNotIn("acme:", write_cfg)
        self.assertRegex(source, r"\nACMESH_SHA256=[0-9a-f]{64}\n")
        self.assertIn('tls-pubkey-sha256=${HY2_PUBPIN}', source)
        # 巡检：有 acme_sh 的节点就算没有 fw_acme 也要续期；删节点先 acme-forget
        self.assertIn('[ -f "${_ad}fw_acme" ] || [ -f "${_ad}acme_sh" ] || continue', source)
        self.assertEqual(source.count("acme-forget \"$_d_id\""), 2)


class AlpineOpenRCTest(unittest.TestCase):
    """在 64MB 的 Alpine（OpenRC、busybox）上实测发现的问题。"""

    def test_openrc_services_are_supervised(self):
        source = INSTALLER.read_text()
        fn = between("_openrc_bg() {", "\n# 从系统随机数源")
        with tempfile.TemporaryDirectory() as d:
            Path(d, "supervise-daemon").write_text("#!/bin/sh\n")
            os.chmod(os.path.join(d, "supervise-daemon"), 0o755)
            with_sd = run_sh(f"PATH={d}:$PATH\n" + fn + "\n_openrc_bg")
        self.assertIn('supervisor="supervise-daemon"', with_sd.stdout)
        self.assertIn("respawn_max=0", with_sd.stdout)
        without = run_sh("PATH=/nonexistent\n" + fn + "\n_openrc_bg")
        self.assertEqual(without.stdout, 'command_background="yes"')
        # 节点、到点删除、巡检三个 OpenRC 服务都要被看着
        self.assertEqual(source.count("$(_openrc_bg)"), 2)
        self.assertIn('_ao_bg=\'supervisor="supervise-daemon"', source)
        # 函数要定义在脚本前面：write_helper_cmds / arm_expire_watch 在主流程前段就会调用
        self.assertLess(source.index("_openrc_bg() {"), source.index("\nwrite_helper_cmds\n"))

    def test_service_rewrite_stops_old_process_first(self):
        block = between('  elif command -v rc-service >/dev/null 2>&1; then', 'RCEOF')
        self.assertIn('rc-service "$_si_svc" stop', block)
        self.assertIn('pkill -f "$_si_cfg"', between('rc-service "$_si_svc" zap', 'rc-service "$_si_svc" start'))

    def test_update_mode_supervises_existing_openrc_nodes(self):
        source = INSTALLER.read_text()
        self.assertIn("grep -q '^supervisor=\"supervise-daemon\"' \"/etc/init.d/xray-node-$_u3\"", source)

    def test_no_pgrep_x(self):
        # busybox 的 pgrep -x 匹配不到进程名
        code = [l for l in INSTALLER.read_text().splitlines() if not l.lstrip().startswith("#")]
        self.assertFalse([l for l in code if "pgrep -x" in l])

    def test_readonly_proc_write_is_silent(self):
        self.assertIn("{ printf '1\\n' > /proc/sys/vm/overcommit_memory; } 2>/dev/null", INSTALLER.read_text())

    def test_cert_pin_without_openssl(self):
        with tempfile.TemporaryDirectory() as d:
            key = os.path.join(d, "k.pem")
            cert = os.path.join(d, "c.pem")
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert,
                            "-days", "1", "-subj", "/CN=www.samsung.com"], check=True, capture_output=True)
            want = subprocess.run(f"openssl x509 -in {cert} -outform der | openssl dgst -sha256", shell=True,
                                  capture_output=True, text=True).stdout.split()[-1].upper()
            fns = between("_sha256_of() {", "\n# _gh_get ") + "\n" + between("_cert_pin() {", "\n_timeout_cmd() {")
            # 把 openssl 藏起来，只留 base64 / sha256 工具
            bindir = os.path.join(d, "bin")
            os.makedirs(bindir)
            for tool in ("awk", "base64", "rm", "tr", "sha256sum", "shasum", "perl", "cat"):
                p = subprocess.run(["sh", "-c", f"command -v {tool}"], capture_output=True, text=True).stdout.strip()
                if p:
                    os.symlink(p, os.path.join(bindir, tool))
            got = run_sh(f"PATH={bindir}\n" + fns + f"\n_cert_pin {cert}")
            self.assertEqual(got.stdout, want)

    def test_tuic_surge_line_pins_cert(self):
        fn = between("_cq_ok() {", "\n_cq_surge_line() {") + "\n" + between("_cq_surge_line() {", "\n_cq_section() {")
        env = ('CQ_PROTO=tuic CQ_NAME=n CQ_HOST=1.2.3.4 CQ_PORT=443 CQ_UUID=u CQ_PASS=p\n')
        pinned = run_sh(fn + "\n" + env + "CQ_PIN=" + "AB" * 32 + "\n_cq_surge_line")
        self.assertIn("server-cert-fingerprint-sha256=" + "AB" * 32, pinned.stdout)
        self.assertNotIn("skip-cert-verify=true", pinned.stdout)
        old = run_sh(fn + "\n" + env + "CQ_PIN=\n_cq_surge_line")
        self.assertIn("skip-cert-verify=true", old.stdout)

    def test_valid_ip_rejects_trailing_and_leading_colon(self):
        fn = between("_valid_ip() {", "\n# ---------- 下载工具 ----------")
        for bad in ("2001:db8::1:", ":2001:db8::1", "2001:db8:0:0:0:0:0:1:"):
            r = run_sh(f"{fn}\n_valid_ip 6 '{bad}'")
            self.assertNotEqual(r.returncode, 0, bad)
        for ok in ("2001:db8::1", "::1", "[2001:db8::1]", "2001:db8:0:0:0:0:0:1"):
            r = run_sh(f"{fn}\n_valid_ip 6 '{ok}'")
            self.assertEqual(r.returncode, 0, ok)

    def test_hop_taken_ignores_malformed_single_sided_range(self):
        fn = between("_hop_taken() {", "\n# 随机挑一个没人用的端口当默认值")
        with tempfile.TemporaryDirectory() as d:
            n1 = os.path.join(d, "1")
            os.makedirs(n1)
            with open(os.path.join(n1, "hop"), "w") as f:
                f.write("main=20000\nports=20001-,-20002,30000-30010\n")
            r = run_sh(f'{fn}\nXRAY_NODES_DIR="{d}"\n_hop_taken 25000 25000')
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertEqual(r.stderr, "")
            hit = run_sh(f'{fn}\nXRAY_NODES_DIR="{d}"\n_hop_taken 30005 30005')
            self.assertEqual(hit.returncode, 0)
            self.assertEqual(hit.stdout, "1")

    def test_vmess_link_uses_standard_base64(self):
        import base64, json
        sec = between('# ---------- 13. 生成节点链接 ----------', '# ---------- 14. 保存 + jiedian 命令 ----------')
        start = sec.index('  vmess)\n')
        block = sec[start:sec.index('\n  ss)', start)]
        r = run_sh(
            'NODE_NAME="未知地区Vmess"\nSERVER_IP="1.2.3.4"\nLINK_PORT="443"\nUUID="11111111-2222-3333-4444-555555555555"\nWS_PATH="/abc"\n'
            + 'case vmess in\n' + block + '\nesac\nprintf "%s" "$LINK"'
        )
        self.assertTrue(r.stdout.startswith("vmess://"), r.stdout)
        payload = r.stdout[len("vmess://"):]
        self.assertNotIn("-", payload)
        self.assertNotIn("_", payload)
        decoded = json.loads(base64.b64decode(payload, validate=True).decode("utf-8"))
        self.assertEqual(decoded["ps"], "未知地区Vmess")

    def test_fstype_returns_last_mount_entry(self):
        fn = between("_fstype() {", "\n# 64MB / 128MB")
        with tempfile.TemporaryDirectory() as d:
            mounts = os.path.join(d, "mounts")
            with open(mounts, "w") as f:
                f.write("rootfs / rootfs rw 0 0\ntmpfs / tmpfs rw 0 0\n")
            patched = fn.replace("/proc/mounts", mounts)
            self.assertEqual(run_sh(patched + "\n_fstype /").stdout.strip(), "tmpfs")
            with open(mounts, "w") as f:
                f.write("tmpfs / tmpfs rw 0 0\n/dev/vda1 / ext4 rw 0 0\n")
            self.assertEqual(run_sh(patched + "\n_fstype /").stdout.strip(), "ext4")

    def test_audit_regression_invariants(self):
        source = INSTALLER.read_text()
        # BBR 先 modprobe tcp_bbr 再查 tcp_available_congestion_control
        bbr_block = between("# ---------- 14b. BBR 加速", "# ---------- 15. 显示结果")
        self.assertIn("modprobe tcp_bbr", bbr_block)
        self.assertLess(bbr_block.index("modprobe tcp_bbr"), bbr_block.index("sysctl -w net.ipv4.tcp_congestion_control=bbr"))
        # _cq_fix_nodetxt 和 _apt_do 用 POSIX grep -E 而非 GNU BRE \|
        cq_block = between("_cq_fix_nodetxt() {", "\n_cq_strip_xray() {")
        self.assertIn("grep -qE '^拦截 QUIC: |^想在客户端也拦：'", cq_block)
        apt_block = between("_apt_do() {", "\n# _dep_fail")
        self.assertIn('grep -qiE "could not get lock|unable to lock|waiting for.*lock"', apt_block)
        # _ipv6_gai 在 umask 077 下新建的 gai.conf 必须设为 644，让普通用户 xray-node 也能读
        gai_block = between("_ipv6_gai() {", "\n_ipv6_boot_unit() {")
        self.assertIn('chmod 644 "$_gai"', gai_block)
        # Hysteria2 的 TCP 伪装网站不能抢占 acme.sh 续期要用的端口（80 或 443）
        hy_cfg_block = between("# ---------- 官方 Hysteria2 配置 ----------", "# ---------- sing-box 配置")
        self.assertIn('[ "$PORT" != "$_hy_acme_p" ]', hy_cfg_block)
        # _hy_acmesh_issue 支持 --listen-v6
        acme_block = between("_hy_acmesh_issue() {", "\n# ---------- 阻止 QUIC")
        self.assertIn("--listen-v6", acme_block)
        # _svc_install 切换 xray-node 时给所有已有 Hysteria2 节点同步权限
        svc_block = between("_svc_install() {", "\n_svc_restart() {")
        self.assertIn('for _si_d in /etc/xray-node/nodes/*/; do', svc_block)
        # _ipv6_turn_off 整个过程都忽略 HUP
        iv_block = between("_ipv6_turn_off() {", "\n_ipv6_turn_on() {")
        self.assertLess(iv_block.index("trap '' HUP"), iv_block.index("_ipv6_rebind_nodes"))
        self.assertGreater(iv_block.rindex("trap - HUP"), iv_block.index("_ipv6_strip_links"))
        # _ipv6_rebind_nodes 回滚时还原 hop 文件
        rb_block = between("_ipv6_rebind_nodes() {", "\n_ipv6_persist() {")
        self.assertIn('hop.bak-ipv6off', rb_block)
        # 后台脚本与快捷命令都补齐 PATH（追加在后面不覆盖测试 stub）
        for marker in ("xray-node-fw-restore <<'FWEOF'", "xray-node-expire.tmp\" <<'EXPEOF'",
                       "jiedian <<'JDEOF'", "shanjiedian <<'XZEOF'"):
            pos = source.index(marker)
            self.assertIn('PATH="${PATH:+$PATH:}/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"', source[pos:pos + 350], marker)
        # IPv6 方括号剥离在 _geo_cc 之前
        ip_block = between("# ---------- 3. 问：IPv4 还是 IPv6", "# ---------- 4. 问：协议")
        self.assertLess(ip_block.index("SERVER_IP=${SERVER_IP#\\[}"), ip_block.index("_geo_cc"))
        # _dns64_on 写 resolv.conf 后恢复 644，_dns64_recover 也处理 .none
        dns64_block = between("_dns64_on() {", "\n# ---------- DNS 坏了")
        self.assertIn("chmod 644 /etc/resolv.conf", dns64_block)
        self.assertIn("resolv.conf.xray-node-bak.none", between("_dns64_recover() {", "\n# ---------- DNS 坏了"))
        # prepare_low_memory 在 fallocate 被 swapon 拒绝时回退到 dd
        low_block = between("prepare_low_memory() {", "\n# ---------- 下载三个内核")
        self.assertIn("_used_falloc", low_block)
        self.assertIn("_sw_dd", low_block)
        # OpenRC 到点自拆：先 rc-update del 再 trap '' TERM 再 stop；兜底循环也会清 PID
        exp_block = between("if [ -d \"$NODES_DIR\" ]; then", "\nexit 0\nEXPEOF")
        self.assertLess(exp_block.index("rc-update del xray-node-expire"), exp_block.index("rc-service xray-node-expire stop"))
        self.assertIn("trap '' TERM", exp_block)
        self.assertIn("XRAY_EXPIRE_PID", exp_block)

    def test_readme_command_no_t2_for_busybox_and_keeps_curl_error(self):
        readme = (INSTALLER.parent / "README.md").read_text()
        start = readme.index("```bash\n") + len("```bash\n")
        cmd = readme[start:readme.index("\n```", start)].strip()
        self.assertIn('if h curl;then curl -fsSL', cmd)
        self.assertNotIn('-T 15 -t 2', cmd)
        self.assertIn('-T 15 $T $u', cmd)


class FullAuditRound2FixesTest(unittest.TestCase):
    def test_reality_domain_check_skips_honestly_and_uses_xray_or_curl(self):
        sec9c = between("# ---------- 9c. REALITY 伪装域名可用性检查 ----------", "# 前面的输入和下载都成功后才创建新节点目录")
        # 1) 没有任何检测工具时：打印跳过验证，绝不矛盾打印“验证通过”
        with tempfile.TemporaryDirectory() as tmp:
            empty_bin = Path(tmp) / "empty"
            empty_bin.mkdir()
            for tool in ("grep", "tr", "sed", "cat"):
                src = shutil.which(tool)
                if src:
                    os.symlink(src, empty_bin / tool)
            script = (
                f'PATH="{empty_bin}"\n'
                'step() { echo "STEP $1"; }; info() { echo "INFO $1"; }; warn() { echo "WARN $1"; }\n'
                '_timeout_cmd() { shift; "$@"; }\n'
                'NEED_REALITY=1; CORE=sing-box; XRAY_BIN=/nonexistent/xray; REALITY_DOMAIN=www.samsung.com\n'
                + sec9c
            )
            res = subprocess.run(["sh", "-c", script], text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("没有可用的检测工具，跳过验证", res.stdout)
            self.assertNotIn("伪装域名验证通过", res.stdout)
            self.assertNotIn("验证没通过", res.stdout)

        # 2) CORE=sing-box 但机器已有 XRAY_BIN：复用 xray tls ping
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_xray = root / "xray"
            fake_xray.write_text('#!/bin/sh\necho "Handshake succeeded TLS 1.3"\n')
            fake_xray.chmod(0o755)
            script = (
                'step() { :; }; info() { echo "INFO $1"; }; warn() { echo "WARN $1"; }\n'
                '_timeout_cmd() { shift; "$@"; }\n'
                f'NEED_REALITY=1; CORE=sing-box; XRAY_BIN="{fake_xray}"; REALITY_DOMAIN=www.samsung.com\n'
                + sec9c
            )
            res = subprocess.run(["sh", "-c", script], text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("伪装域名验证通过：www.samsung.com", res.stdout)

        # 3) 无 xray / openssl，老版 curl 不支持 --tlsv1.3（返回 2）：跳过验证且不误报通过
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "bin"
            b.mkdir()
            for tool in ("grep", "tr", "sed"):
                src = shutil.which(tool)
                if src:
                    os.symlink(src, b / tool)
            (b / "curl").write_text("#!/bin/sh\nexit 2\n")
            (b / "curl").chmod(0o755)
            script = (
                f'PATH="{b}"\n'
                'step() { :; }; info() { echo "INFO $1"; }; warn() { echo "WARN $1"; }\n'
                '_timeout_cmd() { shift; "$@"; }\n'
                'NEED_REALITY=1; CORE=sing-box; XRAY_BIN=/nonexistent/xray; REALITY_DOMAIN=www.samsung.com\n'
                + sec9c
            )
            res = subprocess.run(["sh", "-c", script], text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("没有可用的检测工具，跳过验证", res.stdout)
            self.assertNotIn("伪装域名验证通过", res.stdout)

    def test_dl_hysteria_reuses_existing_binary_without_overwriting_or_marking(self):
        fn = between("_hysteria_local_ver() {", "\ndl_hysteria() {")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hy_bin = root / "hysteria"
            hy_bin.write_text('#!/bin/sh\necho "Version:\tv2.10.0"\n')
            hy_bin.chmod(0o755)
            calls = root / "calls.log"
            script = (
                f'HY_BIN="{hy_bin}"; MACH=amd64; FORCE_DL=0\n'
                'step() { :; }; info() { echo "INFO $1"; }; warn() { :; }; die() { echo "DIE $1" >&2; exit 1; }\n'
                f'_latest_hysteria_ver() {{ echo "LATEST" >> "{calls}"; echo "2.14.0"; }}\n'
                f'mark_our_bin() {{ echo "MARK $1" >> "{calls}"; }}\n'
                + fn + "\n_dl_hysteria_inner\n"
            )
            res = subprocess.run(["sh", "-c", script], text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("Hysteria2 已存在，直接用现有的：v2.10.0", res.stdout)
            self.assertFalse(calls.exists(), "should neither query latest nor call mark_our_bin when reusing")

    def test_hy2_cert_pin_strips_colons_and_falls_back_without_openssl(self):
        sec9b = between("# ---------- 9b. 自签证书", "# ---------- 10. 写配置文件")
        cert_pin = between("_cert_pin() {", "\n_timeout_cmd() {")
        sha_fn = between("_sha256_of() {", "\n# _gh_get ")
        # 1) pinSHA256 带冒号时也能正常解析
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nd = root / "node"
            nd.mkdir()
            hy = root / "hysteria"
            pin_colons = ":".join(["ab"] * 32)
            hy.write_text(
                '#!/bin/sh\n'
                'while [ $# -gt 0 ]; do\n'
                '  case "$1" in --cert) c="$2"; shift 2 ;; --key) k="$2"; shift 2 ;; *) shift ;; esac\n'
                'done\n'
                'printf "%s\\n%s\\n%s\\n" "-----BEGIN CERTIFICATE-----" "AQID" "-----END CERTIFICATE-----" > "$c"\n'
                'printf "KEY\\n" > "$k"\n'
                f'printf "pinSHA256: {pin_colons}\\n"\n'
            )
            hy.chmod(0o755)
            script = (
                'step() { :; }; info() { :; }; warn() { :; }; die() { echo "DIE $1" >&2; exit 1; }\n'
                'drop_page_cache() { :; }\n'
                f'PROTO=hy2; HY_BIN="{hy}"; HY2_CERT_HOST=deb.debian.org; NODE_DIR="{nd}"\n'
                + sha_fn + "\n" + cert_pin + "\n" + sec9b + '\nprintf "PIN=%s\\n" "$HY2_PIN"\n'
            )
            res = subprocess.run(["sh", "-c", script], text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn(f"PIN={'AB' * 32}", res.stdout)

        # 2) hysteria 不输出 pinSHA256 且无 openssl 时：通过 _cert_pin 从 cert.pem 算出指纹
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nd = root / "node"
            nd.mkdir()
            hy = root / "hysteria"
            hy.write_text(
                '#!/bin/sh\n'
                'while [ $# -gt 0 ]; do\n'
                '  case "$1" in --cert) c="$2"; shift 2 ;; --key) k="$2"; shift 2 ;; *) shift ;; esac\n'
                'done\n'
                'printf "%s\\n%s\\n%s\\n" "-----BEGIN CERTIFICATE-----" "AQID" "-----END CERTIFICATE-----" > "$c"\n'
                'printf "KEY\\n" > "$k"\n'
            )
            hy.chmod(0o755)
            b = root / "bin"
            b.mkdir()
            for tool in ("awk", "sed", "tr", "head", "chmod", "rm", "base64", "sha256sum", "shasum"):
                src = shutil.which(tool)
                if src:
                    os.symlink(src, b / tool)
            script = (
                f'PATH="{b}"\n'
                'step() { :; }; info() { :; }; warn() { :; }; die() { echo "DIE $1" >&2; exit 1; }\n'
                'drop_page_cache() { :; }\n'
                f'PROTO=hy2; HY_BIN="{hy}"; HY2_CERT_HOST=deb.debian.org; NODE_DIR="{nd}"\n'
                + sha_fn + "\n" + cert_pin + "\n" + sec9b + '\nprintf "PIN=%s\\n" "$HY2_PIN"\n'
            )
            res = subprocess.run(["sh", "-c", script], text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            # sha256(b"\x01\x02\x03") = 039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81
            self.assertIn("PIN=039058C6F2C0CB492C533B0A4D14EF77CC0F78ABCCCED5287D84A1A2011CFB81", res.stdout)

    def test_hy_migrate_hop_all_rolls_back_when_hop_check_fails(self):
        fns = between("_hy_set_listen() {", "\n# ---------- 阻止 QUIC")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nodes = root / "nodes"
            nd = nodes / "1"
            nd.mkdir(parents=True)
            (nd / "core").write_text("hysteria\n")
            orig_cfg = 'listen: ":443,20000-20010"\nauth:\n  password: "abc"\n'
            (nd / "config.yaml").write_text(orig_cfg)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            hop = fake_bin / "xray-node-hop"
            hop.write_text('#!/bin/sh\n[ "$1" = down ] && exit 0\nexit 1\n')
            hop.chmod(0o755)
            patched = fns.replace("/etc/xray-node/nodes", str(nodes))
            script = (
                f'XRAY_BIN_DIR="{fake_bin}"\n'
                'info() { echo "INFO $1"; }; warn() { echo "WARN $1"; }\n'
                '_svc_restart() { :; }; wait_for_port() { return 0; }\n'
                + patched + "\n_hy_migrate_hop_all\n"
            )
            res = subprocess.run(["sh", "-c", script], text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("已恢复原来的配置", res.stdout)
            self.assertEqual((nd / "config.yaml").read_text(), orig_cfg)
            self.assertFalse((nd / "hop").exists())

    def test_mihomo_yaml_quotes_ipv6_and_numeric_credentials(self):
        urlenc = between("_urlenc() {", "\n_node_name() {")
        cq_funcs = between("_cq_ok() {", "\n_cq_strip_xray() {")
        sec13 = between("# ---------- 13. 生成节点链接 ----------", "# ---------- 14. 保存 + jiedian 命令 ----------")
        sec14 = between("# ---------- 14. 保存 + jiedian 命令 ----------", "\nwrite_helper_cmds")
        with tempfile.TemporaryDirectory() as tmp:
            nd = Path(tmp) / "1"
            nd.mkdir()
            script = (
                "step() { :; }; info() { :; }; warn() { :; }; die() { echo \"DIE $1\" >&2; exit 1; }\n"
                + urlenc + "\n" + cq_funcs + "\n"
                "PROTO=socks5; PROTO_NAME=SOCKS5; NODE_NAME='v6Socks'\n"
                "SERVER_IP='2a01:4f8:c2c:1234::'; LINK_IP='[2a01:4f8:c2c:1234::]'\n"
                "PORT=1080; LINK_PORT=1080; IPVER=6; NODE_KIND=permanent\n"
                "SOCKS_USER='1234567890123456'; SOCKS_PASS='00112233445566778899001122334455'\n"
                f"NODE_DIR='{nd}'\n"
                + sec13 + "\n" + sec14 + "\n"
            )
            res = subprocess.run(["sh", "-c", script], text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            nt = (nd / "node.txt").read_text()
            self.assertIn('server: "2a01:4f8:c2c:1234::"', nt)
            self.assertIn('username: "1234567890123456"', nt)
            self.assertIn('password: "00112233445566778899001122334455"', nt)

    def test_jiedian_snell6_shows_loon_and_surge(self):
        jd = between("cat > /usr/local/bin/jiedian <<'JDEOF'\n", "\nJDEOF").split("\n", 1)[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nd = root / "1"
            nd.mkdir()
            (nd / "node.txt").write_text(
                "snell://aabbccdd00112233445566778899aabb@1.2.3.4:23457?version=6&mode=default&reuse=true#HK6\n"
                "节点名: 香港Snell6\n"
                "协议: Snell v6\n"
                "地址: 1.2.3.4\n"
                "端口: 23457\n"
                "香港Snell6 = snell, 1.2.3.4, 23457, psk=aabbccdd00112233445566778899aabb, version=6, mode=default, reuse=true, block-quic=on\n"
                '香港Snell6 = Snell,1.2.3.4,23457,"aabbccdd00112233445566778899aabb",version=6,mode=default,udp=true,block-quic=true\n'
            )
            patched = "id() { echo 0; }\n" + jd.replace("/etc/xray-node/nodes", str(root)).replace("/usr/local/bin/xray-node-expire", "/nonexistent")
            res = subprocess.run(["sh", "-c", patched], text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn(
                '香港Snell6 = Snell,1.2.3.4,23457,"aabbccdd00112233445566778899aabb",version=6,mode=default,udp=true,block-quic=true',
                res.stdout,
            )
            self.assertNotIn("Loon 不支持 Snell v6", res.stdout)
            self.assertNotIn("旧版脚本装的", res.stdout)

    def test_resolv_restore_preserves_backup_when_target_read_only(self):
        fn = between("_resolv_restore() {", "\n_dfb_undo() {")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bak = root / "resolv.bak"
            bak.write_text("nameserver 9.9.9.9\n")
            target = root / "ro_dir" / "resolv.conf"
            target.parent.mkdir()
            target.write_text("nameserver 1.1.1.1\n")
            target.chmod(0o444)
            target.parent.chmod(0o555)
            try:
                patched = fn.replace("/etc/resolv.conf", str(target))
                res = subprocess.run(["sh", "-c", f'{patched}\n_resolv_restore "{bak}"\n'], text=True, capture_output=True)
                self.assertEqual(res.stderr.strip(), "")
                if os.geteuid() != 0:
                    self.assertNotEqual(res.returncode, 0)
                    self.assertTrue(bak.exists(), "backup must remain when restore write fails")
            finally:
                target.parent.chmod(0o755)
                target.chmod(0o644)

    def test_unpack_drip_fails_when_upstream_extractor_fails(self):
        helpers = between('_PACE_PID=""', "_http_save() {")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            (fake_bin / "unzip").write_text('#!/bin/sh\nif [ "$1" = -l ]; then echo "2000000 01-01-2026 00:00 xray"; exit 0; fi\nhead -c 2000000 /dev/zero\nexit 1\n')
            (fake_bin / "unzip").chmod(0o755)
            out = root / "xray.new"
            script = (
                f'PATH="{fake_bin}:$PATH"\nLOW_MEM=1\n'
                + helpers
                + f'\n_drip_to() {{ cat > "$1"; }}\n_unpack_drip zip "{root}/a.zip" xray "{out}"\n'
            )
            res = subprocess.run(["sh", "-c", script], text=True, capture_output=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse(out.exists())

    def test_round2_static_safety_and_permissions_guards(self):
        # 1) OpenRC init 脚本统一 chmod 755（避免 umask 077 下变成 0700）
        self.assertIn("chmod 755 /etc/init.d/${_si_svc}", between("_svc_install() {", "\n_svc_restart() {"))
        self.assertIn("chmod 755 /etc/init.d/xray-node-expire", between("arm_expire_watch() {", "\n# ---------- 设备数量限制"))
        self.assertIn("chmod 755 /etc/init.d/xray-node-fw", between("_save_fw_light() {", "\n# 把刚加的放行规则保存下来"))
        # 2) /etc/sysctl.d 与 _ipv6_persist 目录显式 chmod 755
        self.assertIn("chmod 755 /etc/sysctl.d", between("prepare_low_memory() {", "\n# ---------- 下载三个内核"))
        self.assertIn("chmod 755 /etc/sysctl.d", between("# ---------- 14b. BBR 加速", "# ---------- 15. 显示结果"))
        self.assertIn('chmod 755 "$_cdir"', between("_ipv6_persist() {", "\n# 关掉 IPv6 后"))
        # 3) POSIX dash/ash 下不能对特殊内建 : 做带 || 的重定向失败捕获
        self.assertIn('{ true > "$1"; } 2>/dev/null || return 1', between("_drip_to() {", "\n# _unpack_drip"))
        self.assertIn('{ true > /etc/resolv.conf.xray-node-bak.none; } 2>/dev/null || return 1', between("_dns64_on() {", "\n_dns64_off() {"))
        # 4) _virt_kind 支持 podman 且用 tr '\0' '\n' 兼容 BusyBox grep
        vk = between("_virt_kind() {", "\n# 端口跳跃打不开时")
        self.assertIn("/run/.containerenv", vk)
        self.assertIn("tr '\\0' '\\n' < /proc/1/environ", vk)
        # 5) _hy_acmesh_issue 装完包后 hash -r 且始终检查 openssl
        ac = between("_hy_acmesh_issue() {", "\n# 写 Hysteria2 的配置文件")
        self.assertIn("hash -r 2>/dev/null || true", ac)
        self.assertLess(ac.index('warn "openssl 没装上，申请不了证书"'), ac.index('[ "$HY2_ACME_TYPE" != "tls" ]'))
        # 6) 11b Hysteria2 先回退单栈监听，再考虑永久写 hy_root
        s11b = between("_svc_recheck() {", "\n# 端口跳跃：不靠")
        self.assertLess(s11b.index('HY_LISTEN="0.0.0.0:$PORT"'), s11b.index("true > /etc/xray-node/hy_root"))
        # 7) 2c 老版迁移识别大写 Hysteria2
        s2c = between("# ---------- 2c. 老版本迁移", "# ---------- 2d. 已有节点时的主菜单")
        self.assertIn("hy2|hysteria2|Hysteria2|tuic|TUIC", s2c)
        # 8) 14b BBR 兼容无 sysctl 的 /proc/sys 回退与 Alpine OpenRC sysctl boot
        bbr = between("# ---------- 14b. BBR 加速", "# ---------- 15. 显示结果")
        self.assertIn("/proc/sys/net/ipv4/tcp_congestion_control", bbr)
        self.assertIn("rc-update add sysctl boot", bbr)
        # 9) _save_fw 装完 iptables-persistent 后 hash -r，失败继续回退 _save_fw_light
        sfw = between("_save_fw() {", "\n# 放行端口 =")
        self.assertIn("hash -r 2>/dev/null || true", sfw)
        self.assertIn("netfilter-persistent save >/dev/null 2>&1; then\n        info", sfw)
        # 10) _ipv6_apply 包裹整个重定向避免只读 /proc/sys 报错刷屏
        self.assertIn('{ printf \'%s\\n\' "$_iv" > "$_f"; } 2>/dev/null || true', between("_ipv6_apply() {", "\n_ipv6_sysctl_block() {"))

    def test_round3_udp_port_match_only_local_column(self):
        fn_pi = between("port_in_use() {", "\n# 别的 Hysteria2")
        fn_wp = between("wait_for_port() {", "\n# 小内存机器")
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = Path(tmp) / "bin"
            fake_bin.mkdir()
            # 模拟出站连接远端 443，本地端口是 54321（并非监听 443）
            (fake_bin / "ss").write_text(
                "#!/bin/sh\n"
                "echo 'State  Recv-Q Send-Q Local Address:Port Peer Address:Port'\n"
                "echo 'ESTAB  0      0      10.0.0.2:54321     1.2.3.4:443'\n"
            )
            (fake_bin / "ss").chmod(0o755)
            r1 = subprocess.run(["sh", "-c", f'PATH="{fake_bin}:$PATH"\n{fn_pi}\nport_in_use 443 udp\n'], text=True, capture_output=True)
            self.assertNotEqual(r1.returncode, 0, "must not match peer port 443")
            r2 = subprocess.run(["sh", "-c", f'PATH="{fake_bin}:$PATH"\n{fn_pi}\nport_in_use 54321 udp\n'], text=True, capture_output=True)
            self.assertEqual(r2.returncode, 0, "must match local port 54321")
            r3 = subprocess.run(["sh", "-c", f'PATH="{fake_bin}:$PATH"\n{fn_wp}\nwait_for_port 443 udp 1\n'], text=True, capture_output=True)
            self.assertNotEqual(r3.returncode, 0, "wait_for_port must not match peer port 443")

    def test_round3_apt_do_timeout_returns_fast_and_preserves_log(self):
        fn = between("_timeout_cmd() {", "\n# _dep_fail")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            calls = root / "calls"
            log = root / "apt.log"
            (fake_bin / "timeout").write_text(
                f'#!/bin/sh\necho "TIMEOUT $*" >> "{calls}"\necho "Err: network timeout" >&2\nexit 124\n'
            )
            (fake_bin / "timeout").chmod(0o755)
            (fake_bin / "dpkg").write_text(
                f'#!/bin/sh\necho "DPKG $*" >> "{calls}"\nexit 0\n'
            )
            (fake_bin / "dpkg").chmod(0o755)
            script = f'PATH="{fake_bin}:$PATH"\n_dep_log="{log}"\n{fn}\n_apt_do "更新源" 5 -- update -qq\n'
            res = subprocess.run(["sh", "-c", script], text=True, capture_output=True)
            self.assertNotEqual(res.returncode, 0)
            recorded = calls.read_text()
            self.assertEqual(recorded.count("TIMEOUT"), 1, f"should not loop 10 times on 124: {recorded}")
            self.assertNotIn("DPKG", recorded)
            self.assertIn("network timeout", log.read_text())

    def test_round3_security_and_posix_guards(self):
        source = INSTALLER.read_text()
        # 1) 不再残留 POSIX 特殊内建 `: >` 重定向（包括缩进及 `{ : > ...` 形式）
        self.assertIsNone(re.search(r'(?:^|[;&|{])\s*:\s*>\s*\S', source, re.M))
        # 2) pick_dldir 使用 mktemp -d 创建独占 0700 目录
        pd = between("pick_dldir() {", "\n# 卸载时只删")
        self.assertIn("mktemp -d", pd)
        self.assertIn("chmod 700", pd)
        # 3) _hy_fix_existing_ipv6 不能被 _hy6 短路绕过 _v6_listen_ok
        hf = between("_hy_fix_existing_ipv6() {", "\n  for _hd in /etc/xray-node/nodes/*/; do")
        self.assertIn("_v6_listen_ok || return 0", hf)
        self.assertNotIn('[ -n "$_hy6" ] || _v6_listen_ok', hf)
        # 4) gl / jiedian / shanjiedian 非 root 拦截不依赖 [ -f "$0" ]
        self.assertNotIn('if [ "$(id -u)" -ne 0 ] && [ -f "$0" ]; then', source)
        # 5) 定时 Hysteria2 写完 expire 后补调 _hy_perms
        s14 = between("# ---------- 14. 保存 + jiedian 命令", "# ---------- 15. 显示结果")
        self.assertIn('_hy_perms "$NODE_ID" xray-node', s14)
        # 6) _fstab_append_swap 新建 fstab 后 chmod 644
        fs = between("_fstab_append_swap() {", "\n# 64MB / 128MB")
        self.assertIn('chmod 644 "$_fs_file"', fs)
        # 7) _dep_log 按需创建并清理，不在第 2 节顶层无条件 mktemp 泄漏临时文件
        s2_head = between('# ---------- 2. 装依赖', '\n_cert_pin() {')
        self.assertIn('_dep_log=""', s2_head)
        self.assertNotIn('mktemp', s2_head)
        # 8) 后台回退启动处必须检测 nohup 是否存在，且带 </dev/null
        exp_sec = between('# ---------- 定时节点的“到点删除”程序 ----------', '# ---------- 设备数量限制 ----------')
        self.assertIn('if command -v nohup >/dev/null 2>&1; then', exp_sec)
        self.assertIn('nohup "$_aw_loop" </dev/null', exp_sec)
        svc_sec = between('# ---------- 服务（让节点在后台一直跑、开机自启） ----------', '# ---------- Hysteria2 的 IPv4 / IPv6 双栈 ----------')
        self.assertIn('if command -v nohup >/dev/null 2>&1; then', svc_sec)
        self.assertIn("trap '' HUP; exec $_si_bin $_si_args", svc_sec)
        # 9) xray-node-limit 的 _lock 在 exec 8> 前先探测写权限，_ensure 兼容无 nohup 且带 </dev/null
        lim_sec = between('# ---------- 设备数量限制 ----------', '# ---------- gl：输入 gl 直接打开节点主菜单 ----------')
        self.assertIn('{ true >> "$STATE_DIR/.lock"; } 2>/dev/null || return 0', lim_sec)
        self.assertIn('if command -v nohup >/dev/null 2>&1; then', lim_sec)
        self.assertIn('nohup "$SELF" loop </dev/null', lim_sec)
        self.assertIn('chmod 755 "$_lb_dir"', lim_sec)
        # 10) _write_gl_cmd 新建 bin 目录时显式 chmod 755
        gl_sec = between('_write_gl_cmd() {', '# ---------- 写入 jiedian / shanjiedian')
        self.assertIn('chmod 755 "$_gl_dir"', gl_sec)
        # 11) _acmesh_renew 在无 openssl 时不强行 --renew --force
        watch_sec = between('_acmesh_renew() {', '\n_acmesh_forget() {')
        self.assertIn('command -v openssl >/dev/null 2>&1 || return 1', watch_sec)
        # 12) 第 2 节装依赖末尾不能对已清空的 _dep_log 执行裸 rm -f "$_dep_log"
        s2_tail = between('_pkg_add "正在安装 curl"', 'info "系统工具就绪"')
        self.assertNotIn('\n  rm -f "$_dep_log"\n', s2_tail)

    def test_round4_hy_hop_busy_handles_netid_column_in_ss(self):
        fn = between("_hy_hop_busy() {", "\n_hy_collect_hop_ports() {")
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = Path(tmp) / "bin"
            fake_bin.mkdir()
            (fake_bin / "ss").write_text(
                "#!/bin/sh\n"
                "echo 'Netid State  Recv-Q Send-Q Local Address:Port Peer Address:Port'\n"
                "echo 'udp   UNCONN 0      0      0.0.0.0:20007      0.0.0.0:*'\n"
            )
            (fake_bin / "ss").chmod(0o755)
            r = subprocess.run(
                ["sh", "-c", f'PATH="{fake_bin}:$PATH"\nport_in_use() {{ return 1; }}\n{fn}\n_hy_hop_busy 20000 20010\n'],
                text=True, capture_output=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), "20007")

    def test_round5_gnu_wget_caps_retries_and_avoids_duplicate_call(self):
        fn_ip = between("get_ip() {", "\n# ---------- 下载工具 ----------")
        fn_geo = between("_geo_cc() {", "\n_urlenc() {")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            b = root / "bin"
            b.mkdir()
            for tool in ("grep", "tr", "awk", "sed", "wc"):
                src = shutil.which(tool)
                if src:
                    os.symlink(src, b / tool)
            log = root / "wget.log"
            # GNU Wget：get_ip 传 -t 2 且失败后不重复无参数调用；_geo_cc 传 -t 1
            (b / "wget").write_text(
                f'#!/bin/sh\nif [ "$1" = "-V" ]; then echo "GNU Wget 1.21"; exit 0; fi\n'
                f'echo "WGET $*" >> "{log}"\n'
                f'case "$*" in *api.ipify.org*) echo "1.2.3.4"; exit 0 ;; *api.ip.sb*) echo "{{\\"country_code\\":\\"JP\\"}}"; exit 0 ;; esac\n'
                f'exit 1\n'
            )
            (b / "wget").chmod(0o755)
            (b / "ip").write_text("#!/bin/sh\nexit 1\n")
            (b / "ip").chmod(0o755)
            r1 = subprocess.run(["sh", "-c", f'PATH="{b}"\n{fn_ip}\nget_ip 4\n'], text=True, capture_output=True)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(r1.stdout.strip(), "1.2.3.4")
            lines = log.read_text().splitlines()
            # 第一次失败（ifconfig.me）后直接试下一个 URL，不应重复调用无 -4 的 ifconfig.me
            self.assertEqual(len(lines), 2, lines)
            self.assertIn("-t 2 -4 https://ifconfig.me", lines[0])
            self.assertIn("-t 2 -4 https://api.ipify.org", lines[1])

            log.unlink()
            r2 = subprocess.run(["sh", "-c", f'PATH="{b}"\n{fn_geo}\n_geo_cc 1.2.3.4 4\n'], text=True, capture_output=True)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertEqual(r2.stdout.strip(), "JP")
            glines = log.read_text().splitlines()
            self.assertIn("-T 6 -t 1 https://ipinfo.io/1.2.3.4/country", glines[0])

            # BusyBox wget：不传 -t，get_ip 失败后回退无 -4 调用
            log.unlink()
            (b / "wget").write_text(
                f'#!/bin/sh\nif [ "$1" = "-V" ]; then echo "BusyBox v1.36.1" >&2; exit 1; fi\n'
                f'echo "BB $*" >> "{log}"\n'
                f'for a in "$@"; do [ "$a" = "-4" ] && exit 1; done\n'
                f'echo "5.6.7.8"\n'
            )
            r3 = subprocess.run(["sh", "-c", f'PATH="{b}"\n{fn_ip}\nget_ip 4\n'], text=True, capture_output=True)
            self.assertEqual(r3.returncode, 0, r3.stderr)
            self.assertEqual(r3.stdout.strip(), "5.6.7.8")
            blines = log.read_text().splitlines()
            self.assertFalse(any("-t " in l for l in blines), blines)
            self.assertEqual(len(blines), 2, blines)

    def test_round5_dns64_symlink_fail_closed_and_off_reports_error(self):
        fns = between("_dns64_on() {", "\n_dns64_recover() {")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "stub.conf"
            target.write_text("nameserver 127.0.0.53\n")
            resolv = root / "resolv.conf"
            resolv.symlink_to(target)
            patched = fns.replace("/etc/resolv.conf", str(resolv))
            # mv 失败时，符号链接目标绝不能被覆写
            r = subprocess.run(
                ["sh", "-c", f'DNS64_SERVERS="2a00:1098:2b::1"\n_DNS64_ON=0\n_no_ipv4_route() {{ return 0; }}\nwarn() {{ echo "WARN $1"; }}\nmv() {{ return 1; }}\n{patched}\n_dns64_on\n'],
                text=True, capture_output=True,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(target.read_text(), "nameserver 127.0.0.53\n")
            self.assertTrue(resolv.is_symlink())

            # _dns64_off 还原失败时：警告、返回非 0，保持 _DNS64_ON=1 且不删备份
            bak = root / "resolv.conf.xray-node-bak"
            bak.write_text("nameserver 9.9.9.9\n")
            r_off = subprocess.run(
                ["sh", "-c", f'_DNS64_ON=1\nwarn() {{ echo "WARN $1"; }}\nrm() {{ return 1; }}\ncat() {{ return 1; }}\n{patched}\n_dns64_off; rc=$?; echo "RC=$rc ON=$_DNS64_ON"\n'],
                text=True, capture_output=True,
            )
            self.assertIn("RC=1 ON=1", r_off.stdout)
            self.assertIn("WARN 临时 DNS64 还原失败", r_off.stdout)
            self.assertTrue(bak.exists())

    def test_round5_fw_allow_ufw_deny_still_adds_allow(self):
        fn = between("_fw_allow() {", "\n# ---------- 定时节点")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            b = root / "bin"
            b.mkdir()
            for tool in ("grep", "tr", "cat"):
                src = shutil.which(tool)
                if src:
                    os.symlink(src, b / tool)
            log = root / "ufw.log"
            (b / "ufw").write_text(
                f'#!/bin/sh\nif [ "$1" = "status" ]; then echo "443/tcp DENY IN Anywhere"; exit 0; fi\n'
                f'echo "UFW $*" >> "{log}"\nexit 0\n'
            )
            (b / "ufw").chmod(0o755)
            fw_info = root / "fw_info"
            r = subprocess.run(
                ["sh", "-c", f'PATH="{b}"\ninfo() {{ :; }}\nwarn() {{ :; }}\n{fn}\n_fw_allow 443 tcp 4 "{fw_info}" 1\n'],
                text=True, capture_output=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("UFW allow 443/tcp", log.read_text())
            self.assertTrue(fw_info.read_text().startswith("443 tcp 1 "))

    def test_round5_gh_api_dl_parses_minified_json_posix(self):
        fn = between("gh_api_dl() {", "\n# 有 curl 就用 curl")
        r = subprocess.run(
            ["sh", "-c",
             f'{fn}\n'
             '_http_body() { printf \'{"id":1,"assets":[{"id":100,"name":"other.zip"},{"id":202501,"name":"Xray-linux-64.zip"}]}\'; }\n'
             '_http_save() { printf "SAVE %s %s %s\\n" "$1" "$2" "$3"; }\n'
             'gh_api_dl "XTLS/Xray-core" "Xray-linux-64.zip" "/tmp/out.zip"\n'],
            text=True, capture_output=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("https://api.github.com/repos/XTLS/Xray-core/releases/assets/202501 /tmp/out.zip Accept: application/octet-stream", r.stdout)

    def test_round5_cert_pin_rejects_empty_and_invalid_cert(self):
        fns = between("_sha256_of() {", "\n# _gh_get ") + "\n" + between("_cert_pin() {", "\n_timeout_cmd() {")
        empty_sha = "E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = root / "bad.pem"
            bad.write_text("not a cert\n")
            # 1) 有 openssl 但证书无效：必须返回非 0，绝不输出空数据 SHA256
            r1 = subprocess.run(["sh", "-c", f'{fns}\n_cert_pin "{bad}"\n'], text=True, capture_output=True)
            self.assertNotEqual(r1.returncode, 0)
            self.assertNotIn(empty_sha, r1.stdout)
            # 2) 无 openssl 且无 base64：必须返回非 0，绝不输出空数据 SHA256
            b = root / "bin"
            b.mkdir()
            for tool in ("awk", "rm", "tr", "sha256sum", "shasum", "cat"):
                src = shutil.which(tool)
                if src:
                    os.symlink(src, b / tool)
            r2 = subprocess.run(["sh", "-c", f'PATH="{b}"\n{fns}\n_cert_pin "{bad}"\n'], text=True, capture_output=True)
            self.assertNotEqual(r2.returncode, 0)
            self.assertNotIn(empty_sha, r2.stdout)

    def test_round5_wait_node_ports_allows_snell5_tcp_only(self):
        fns = between("_node_port() {", "\n_ver_num() {")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            n5 = root / "1"
            n5.mkdir()
            (n5 / "core").write_text("snell-v5\n")
            (n5 / "fw_info").write_text("23456 tcp 0 0 1 4\n23456 udp 0 0 1 4\n")
            nx = root / "2"
            nx.mkdir()
            (nx / "core").write_text("xray\n")
            (nx / "fw_info").write_text("23457 tcp 0 0 1 4\n23457 udp 0 0 1 4\n")
            stub = 'wait_for_port() { [ "$2" = "tcp" ]; }\n'
            r1 = subprocess.run(["sh", "-c", f'XRAY_NODES_DIR="{root}"\n{stub}{fns}\n_wait_node_ports 1\n'], text=True, capture_output=True)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            r2 = subprocess.run(["sh", "-c", f'XRAY_NODES_DIR="{root}"\n{stub}{fns}\n_wait_node_ports 2\n'], text=True, capture_output=True)
            self.assertNotEqual(r2.returncode, 0)

    def test_round5_hy_set_listen_updates_listenHTTPS_and_cleans_tmp(self):
        fn = between("_hy_set_listen() {", "\n_hy_read_listen() {")
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.yaml"
            cfg.write_text('listen: ":443"\nmasquerade:\n  type: proxy\n  listenHTTPS: ":443"\n')
            r = subprocess.run(["sh", "-c", f'{fn}\n_hy_set_listen "{cfg}" "0.0.0.0:443"\n'], text=True, capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            text = cfg.read_text()
            self.assertIn('listen: "0.0.0.0:443"', text)
            self.assertIn('listenHTTPS: "0.0.0.0:443"', text)
            # 无 listen 行时返回失败且不残留 .tmp
            bad = Path(tmp) / "bad.yaml"
            bad.write_text("auth:\n  type: password\n")
            r2 = subprocess.run(["sh", "-c", f'{fn}\n_hy_set_listen "{bad}" "0.0.0.0:443"\n'], text=True, capture_output=True)
            self.assertNotEqual(r2.returncode, 0)
            self.assertFalse(Path(str(bad) + ".tmp").exists())

    def test_round5_ipv6_strip_links_covers_all_protocols(self):
        fn = between("_ipv6_strip_links() {", "\n_ipv6_turn_off() {")
        with tempfile.TemporaryDirectory() as tmp:
            nd = Path(tmp) / "1"
            nd.mkdir()
            (nd / "node.txt").write_text(
                "vless://u@1.2.3.4:443#v4\n"
                "vless://u@[2001:db8::1]:443#v6\n"
                "trojan://p@[2001:db8::1]:443#v6\n"
                "ss://abc@[2001:db8::1]:443#v6\n"
                "socks5://u:p@[2001:db8::1]:1080#v6\n"
                "v4Node = VLESS,1.2.3.4,443,u\n"
                "v6Node = VLESS,2001:db8::1,443,u\n"
                "v6Socks = SOCKS5,2001:db8::1,1080,u,p\n"
            )
            r = subprocess.run(["sh", "-c", f'XRAY_NODES_DIR="{tmp}"\n{fn}\n_ipv6_strip_links\n'], text=True, capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = (nd / "node.txt").read_text()
            self.assertIn("vless://u@1.2.3.4:443#v4", out)
            self.assertIn("v4Node = VLESS,1.2.3.4,443,u", out)
            self.assertNotIn("2001:db8::1", out)

    def test_round5_vmess_and_ss_b64_fallback_and_empty_guard(self):
        b64_fn = between("b64url() {", "\n# 找出这台服务器的公网 IP")
        sec13 = between("# ---------- 13. 生成节点链接 ----------", "# ---------- 14. 保存 + jiedian 命令 ----------")
        start = sec13.index("  vmess)\n")
        block = sec13[start:sec13.index("\n  anytls)", start)]
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "bin"
            b.mkdir()
            for tool in ("tr", "openssl"):
                src = shutil.which(tool)
                if src:
                    os.symlink(src, b / tool)
            # 无 base64 但有 openssl：回退 openssl base64 -A 成功
            r = subprocess.run(
                ["sh", "-c",
                 f'PATH="{b}"\ndie() {{ echo "DIE $1"; exit 1; }}\n{b64_fn}\n'
                 'NODE_NAME=n SERVER_IP=1.2.3.4 LINK_IP=1.2.3.4 LINK_PORT=443 UUID=u WS_PATH=/p SS_PASS=pass NAME_ENC=n\n'
                 'for PROTO in vmess ss; do\ncase "$PROTO" in\n' + block + '\nesac\necho "$PROTO=$LINK"\ndone\n'],
                text=True, capture_output=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertRegex(r.stdout, r"vmess=vmess://[A-Za-z0-9+/=]+")
            self.assertRegex(r.stdout, r"ss=ss://[A-Za-z0-9_-]+@1\.2\.3\.4:443#n")
            # base64 和 openssl 都没有时：die 而不是生成空链接
            (b / "openssl").unlink()
            r_fail = subprocess.run(
                ["sh", "-c",
                 f'PATH="{b}"\ndie() {{ echo "DIE $1"; exit 1; }}\n{b64_fn}\n'
                 'NODE_NAME=n SERVER_IP=1.2.3.4 LINK_IP=1.2.3.4 LINK_PORT=443 UUID=u WS_PATH=/p SS_PASS=pass NAME_ENC=n\n'
                 'PROTO=vmess; case "$PROTO" in\n' + block + '\nesac\n'],
                text=True, capture_output=True,
            )
            self.assertNotEqual(r_fail.returncode, 0)
            self.assertIn("DIE 无法生成 VMess 链接", r_fail.stdout)

    def test_round5_structural_guards(self):
        self.assertIn("mkdir -p /usr/local/bin && chmod 755 /usr/local/bin", between("_save_fw_light() {", "\n# 把刚加的放行规则保存下来"))
        self.assertIn('_hop_ensure_tool "$1"', between("_hy_hop_probe() {", "\n# ---------- 端口跳跃小程序"))
        self.assertIn('pkill -f "$_si_cfg" >/dev/null 2>&1 && sleep 1', between("_svc_install() {", "\n_svc_restart() {"))
        self.assertIn("key.pem.acme", between("_hy_acmesh_issue() {", "\n# 写 Hysteria2 的配置文件"))
        self.assertIn("_fstab_append_swap", between('if [ -f "$_swapf" ]; then', 'info "正在做 ${_sw}MB 虚拟内存'))
        self.assertIn("command -v zypper >/dev/null 2>&1; then\n      _pkg_add \"正在安装 libstdc++6", between("_snell_try_compat() {", "\n_dl_snell_inner() {"))
        self.assertIn("_ffwl_dirty=1", between("_del_fw() {", "\n_delete_node() {"))
        self.assertIn("_ffwl_dirty=1", between("_del_fw_rules() {", "\n_del_node() {"))


if __name__ == "__main__":
    unittest.main()
