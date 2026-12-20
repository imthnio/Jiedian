# 一键搭建代理节点



支持Debian / Ubuntu / Alpine / CentOS / Arch，x86_64 和 ARM64。NAT、LXC、KVM 精简系统没有 curl 也能装。



```bash
(export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH" DEBIAN_FRONTEND=noninteractive;q(){ "$@">/dev/null 2>&1;};h(){ q command -v $1;};S=;[ "$(id -u)" = 0 ]||{ h sudo&&S=sudo||! h doas||S=doas;};e(){ [ -e $1 ]||[ -L $1 ];};R=/etc/resolv.conf;echo "[1/3] 检查 DNS";g=github.com;r(){ q getent hosts $g||q nslookup $g;};N=/proc/net/route;{ h getent||h nslookup;}&&! r&&{ B=$R.xray-node-orig;K=$R.head;e $B||! e $R||$S cp -P $R $B||exit;d="1.1.1.1 8.8.8.8";[ -r $N ]&&q awk '$2~/^0+$/{exit 1}' $N&&d="2a00:1098:2b::1 2a01:4f8:c2c:123f::1";[ ! -L $R ]||$S rm $R||exit;printf "nameserver %s\n" $d|$S tee $R;$S chmod 644 $R;if r;then { h dhcpcd||[ -f /etc/dhcpcd.conf ];}&&! e $K&&$S cp $R $K;echo "DNS -> $d";else q cmp $R $K&&$S rm $K;e $B||$S rm $R;! e $B||$S mv $B $R||$S cp $B $R||exit;echo DNS 已还原;fi;};T=;h curl||{ wget -V 2>&1|grep -q "GNU Wget"&&T="-t 2"||{ echo "[2/3] 装 curl";if h apt-get;then i(){ a="$S apt-get $1";$a update -qq&&$a install -y curl;};i||{ $S dpkg --configure -a;i "-o Acquire::ForceIPv4=true";};else for p in "apk add --wait 90 --no-cache" "dnf install -y" "yum install -y" "pacman -Sy --noconfirm";do h ${p%% *}&&{ $S $p curl;break;};done;fi;hash -r;};};W=wget;h wget||W="busybox wget";D=$(mktemp -d /tmp/j.XXXXXX)||exit;trap 'rm -rf "$D"' 0;F=$D/i;E=$D/e;G=https://raw.githubusercontent.com/imthnio/Jiedian/main/install.sh;H=https://;for u in $G ${H}v6.gh-proxy.org/$G ${H}gh.llkk.cc/$G ${H}ghproxy.net/$G ${H}cdn.jsdelivr.net/gh/imthnio/Jiedian@main/install.sh;do echo "[3/3] 下载 $u";if h curl;then curl -fsSL --connect-timeout 10 -m 120 -o $F $u;else $W -O $F -q -T 15 $T $u;fi 2>$E&&echo b366e3f5047a9bfa2071d6ee29455c00f956348184b041a6e3b60d81a4cea9db"  $F"|sha256sum -c -&&{ $S sh $F;exit $?;};echo fail:;tail -3 $E;done;echo 安装脚本没下载下来;exit 1)
```


