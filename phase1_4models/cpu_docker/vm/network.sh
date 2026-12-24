# Add the offline client test tools to a new, private guest image.
mkdir -p "$L/net"
for f in "$L"/apt/archives/{iproute2,nftables,libnftables1,libnftnl11,libmnl0,libjansson4,libxtables12,libbpf0}_*.deb;do dpkg-deb -x "$f" "$L/net";done
cp --remove-destination -L "$L/net/bin/ip" "$L/net/usr/sbin/nft" /usr/bin/nsenter "$r/bin/"
LD_LIBRARY_PATH="$L/net/usr/lib/x86_64-linux-gnu" ldd "$L/net/bin/ip" "$L/net/usr/sbin/nft" /usr/bin/nsenter |awk '$3~/^\//{print $3}'|sort -u|xargs cp -L -t "$r/lib/x86_64-linux-gnu/"
cp "$B/image_record.py" "$B/network.py" "$B/relay_test.py" "$r/"
cp adapters.py relay.py live.py client_boot.py "$m/"
mkdir -p "$r/clients" "$r/etc/ssl/certs"
c="$CODEX_HOME/packages/standalone/releases/0.179.0-x86_64-unknown-linux-musl/bin"
a="$CODEX_HOME/../../claude-code/node_modules/.bin/claude"
test "$("$c/codex" --version)" = 'codex-cli 0.179.0'
"$a" --version |grep '^2.1.355 '
cp -L "$c/codex" "$c/codex-code-mode-host" "$r/clients/"
cp -L "$a" "$r/clients/claude"
(cd "$r/clients"; sha256sum claude codex codex-code-mode-host) >"$V/clients.sha256"
if [[ ${P11_LOOPBACK_TEST:-0} == 1 ]]; then
  cp mock_cli.py manage.py receipts.py "$B/loopback_test.py" "$m/"
  cp cpu_docker/guest/bridge_test.py "$m/cpu_docker/guest/"
fi
if [[ ${P11_METADATA_ONLY:-0} == 1 ]]; then
  test "${P11_LOOPBACK_TEST:-0}" = 0
  cp "$B/metadata_guest.py" "$m/"
fi
