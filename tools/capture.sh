#!/usr/bin/env bash
# Records the controller's network traffic for Wireshark.
#   tools/capture.sh [seconds]     writes captures/controller.pcap
# Then in Wireshark filter on:  bacnet  (or)  opcua
set -euo pipefail
cd "$(dirname "$0")/.."
seconds="${1:-20}"
mkdir -p captures
docker run --rm --network "container:$(docker compose ps -q controller)" \
  -v "$PWD/captures:/captures" nicolaka/netshoot:v0.14 \
  sh -c "timeout $seconds tcpdump -i any -w /captures/controller.pcap 'udp port 47808 or tcp port 4840'; chown $(id -u):$(id -g) /captures/controller.pcap"
ls -l captures/controller.pcap
