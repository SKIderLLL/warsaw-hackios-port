#!/bin/sh
# Run locally after extracting warsaw-video and before creating root.apfs.
set -eu
root=${1:?usage: stage-warsaw-video.sh ROOT VIDEO_ARTIFACT_DIR}
video=${2:?missing warsaw-video directory}
fw=$(dirname "$0")/../fw/vpu35_4v.mbn
vt=libannibale-vt.dylib
enc=H264H7.videoencoder
conf=$root/etc/inject.conf
for f in "$fw" "$video/$vt" "$video/$enc" "$conf"; do
    [ -s "$f" ] || { echo "Missing or empty: $f" >&2; exit 1; }
done
grep -q '^/annibale/lib/libannibale-vt\.dylib ' "$conf"
mkdir -p "$root/fw" "$root/lib/VideoEncoders"
install -m 0644 "$fw" "$root/fw/vpu35_4v.mbn"
install -m 0755 "$video/$vt" "$root/lib/$vt"
install -m 0755 "$video/$enc" "$root/lib/VideoEncoders/$enc"
sed 's|^/annibale/lib/libannibale-vt\.dylib .*|/annibale/lib/libannibale-vt.dylib videocodecd mediaserverd cameracaptured Camera com.apple.WebKit.GPU video_decode_test video_player_test airplayd mediaplaybackd replayd|' "$conf" > "$conf.tmp"
cat "$conf.tmp" > "$conf"
rm "$conf.tmp"
cmp "$fw" "$root/fw/vpu35_4v.mbn"
