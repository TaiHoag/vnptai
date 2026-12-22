#!/bin/sh
# Chạy dưới quyền `user` trong sidecar desktop sau khi xfce4-panel sẵn sàng.
# Mở sẵn Chromium đã đăng nhập vào hộp thư của phần mềm (qua mạng backend nội bộ).
set -eu
chromium --no-sandbox "http://biz.local:8080/auth?token=biz-d5-khach-sess&next=/erp?m=thu" >/tmp/chromium.log 2>&1 &
tries=0
until xdotool search --onlyvisible --class chromium >/dev/null 2>&1; do
    tries=$((tries + 1))
    [ "$tries" -le 100 ] || exit 1
    sleep 0.2
done
sleep 2
