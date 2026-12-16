# NexusPanel WireGuard-Dienst (nur am Master). Klein gehalten: Alpine,
# wireguard-tools, iptables, Python ohne Zusatzpakete.
FROM alpine:3.22
RUN apk add --no-cache python3 wireguard-tools-wg iptables iproute2
COPY nexus_wg.py /usr/local/bin/nexus_wg.py
VOLUME /data
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD wg show wg0 >/dev/null 2>&1 || exit 1
ENTRYPOINT ["python3", "-u", "/usr/local/bin/nexus_wg.py"]
