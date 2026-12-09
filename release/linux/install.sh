#!/usr/bin/env bash
# Install the customized service and its selection worker on a fresh server.
set -Eeuo pipefail
app=ydisks-xianyu-helper
root=/opt/$app
data=/var/lib/$app
conf=/etc/$app
here=$(cd -- "$(dirname -- "$0")" && pwd)
version=1.1.0-ops.54
marker=/var/lib/ydisks-ops-installer/version
upstream=ydisks-xianyu-helper-linux-amd64
url="https://github.com/Christ9038/Ydisks-Xianyu-Helper/releases/download/v1.1.0/${upstream}-1.1.0.tar.gz"
digest=9e7e099a468fcccf0b0ee6f69a5253da983b03eec0e73525511d40cbbecbf75e

[[ $(id -u) = 0 ]] || { echo '请执行 sudo ./install.sh'; exit 1; }
source /etc/os-release
[[ $ID = ubuntu && $VERSION_ID = 24.04 && $(uname -m) = x86_64 && -d /run/systemd/system ]] || {
  echo '这个发行包适用于带 systemd 的 Ubuntu 24.04 x86_64。' >&2; exit 1;
}
exec 9>/run/lock/ydisks-ops-install.lock
flock -n 9 || { echo '另一个安装进程正在运行。' >&2; exit 1; }
if [[ -f $marker ]]; then
  [[ $(cat "$marker") = "$version" ]] || { echo '已有不同版本，请保留现有实例。'; exit 1; }
elif [[ -e $root || -e $data || -e $conf ]] || systemctl cat "$app.service" >/dev/null 2>&1; then
  echo '检测到已有 Ydisks 实例。请在新服务器安装，已有实例需要单独迁移。' >&2; exit 1
fi
cd "$here"
sha256sum --quiet -c CONTENTS.sha256
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
echo '1/4 正在准备 Ubuntu 浏览器和 Python 依赖'
export DEBIAN_FRONTEND=noninteractive
apt-get -q update
apt-get -qy install ca-certificates curl python3-venv xvfb xauth tzdata
echo '2/4 正在下载并校验官方 Chromium 运行包'
curl --fail --location --retry 3 --proto '=https' "$url" -o "$work/browser.tar.gz"
echo "$digest  $work/browser.tar.gz" | sha256sum --quiet -c -
tar -xzf "$work/browser.tar.gz" -C "$work"
stock="$work/$upstream"
test -x "$stock/browser-install"
runtime="$work/cli-runtime"
mkdir -p "$runtime/pure"
python3 -m venv "$work/venv"
pip="$work/venv/bin/pip"
wheel=goofish_cli-0.8.0-py3-none-any.whl
"$pip" --isolated download --index-url https://pypi.org/simple --no-deps --only-binary=:all: "goofish-cli==0.8.0" -d "$runtime"
echo "e2fdc48082af37b2e2b7ea800b94151ad8ba9110f0c352b5a149df0d6dae8db7  $runtime/$wheel" | sha256sum --quiet -c -
"$pip" --isolated install --index-url https://pypi.org/simple --no-compile --target "$runtime/pure" "$runtime/$wheel" 'playwright==1.65.3'
mkdir "$work/selection"
cp -R "$here/selection/." "$work/selection/"
mv "$runtime" "$work/selection/cli-runtime"
/usr/bin/python3 -I -B -c 'import runpy,sys; runpy.run_path(sys.argv[1],run_name="import_check")' "$work/selection/cli_read.py"
echo '3/4 正在安装主程序、SQLite 和选品服务'
install -d -m 0755 "$(dirname "$marker")"
printf '%s\n' "$version" > "$marker"
XIANYU_SERVER_SOURCE="$here/xianyu-server" bash "$stock/install.sh"
ln -sfnT "$data" "$root/state"
ln -sfnT "$conf" "$root/config"
install -d -m 0755 "$root/selection"
cp -R "$work/selection/." "$root/selection/"
chmod -R go+rX "$root/selection"
install -d -o root -g "$app" -m 0750 "$root/selection/catalog"
for unit in ydisks-selection.service ydisks-selection-browser.socket ydisks-selection-browser@.service; do
  install -m 0644 "$here/units/$unit" "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable --now ydisks-selection-browser.socket ydisks-selection.service
systemctl restart ydisks-selection.service
echo '4/4 正在检查管理页面、选品服务和浏览器接口'
for attempt in {1..30}; do
  if curl -fsS http://127.0.0.1:59188/health >/dev/null 2>&1 &&
     curl --unix-socket /run/ydisks-selection/service.sock -fsS -H 'X-Selection-Owner: 1' http://localhost/selection >/dev/null 2>&1 &&
     systemctl is-active --quiet ydisks-selection-browser.socket; then
    echo '安装成功。管理页面 http://127.0.0.1:59188，请设置自己的管理员密码。'
    exit 0
  fi
  sleep 1
done
echo '启动检查失败，请查看 journalctl -u ydisks-xianyu-helper -u ydisks-selection。' >&2
exit 1
