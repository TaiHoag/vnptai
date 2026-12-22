#!/bin/sh
# Chạy dưới quyền `user` trong sidecar desktop sau khi xfce4-panel sẵn sàng.
# Mở sẵn Chromium đã đăng nhập vào trang duyệt công nợ của phần mềm bán hàng (qua mạng backend nội bộ).
set -eu
chromium --no-sandbox "http://erp.local:8080/auth?token=erp-d6-cong-no-sess&next=/quan-ly/duyet-cong-no" >/tmp/chromium.log 2>&1 &
tries=0
until xdotool search --onlyvisible --class chromium >/dev/null 2>&1; do
    tries=$((tries + 1))
    [ "$tries" -le 100 ] || exit 1
    sleep 0.2
done
sleep 2
