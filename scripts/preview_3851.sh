#!/usr/bin/env bash
set -euo pipefail

project_dir="$(dirname "$(dirname "$(readlink -f "$0")")")"
set -a
source "$project_dir/.env"
set +a

# 默认连真实库 public，工号即可直接登录；演示数据仍放在独立 schema，
# 需要时用 TRAVEL_SCHEMA=travel_preview_3851 启动 serve。
schema="${TRAVEL_SCHEMA:-public}"
if [[ "$schema" != "public" ]]; then
  export PGOPTIONS="-c search_path=$schema"
fi
export DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1,lbfootfish.top,192.168.100.40,192.168.2.130"
# 公网预览关闭 DEBUG，避免异常页暴露内部信息；HTTP 直连需关闭 HTTPS 强制跳转。
export DJANGO_DEBUG=0
export DJANGO_USE_HTTPS=0

case "${1:-}" in
  setup)
    # 演示数据始终写入独立 schema，不污染真实库。
    export PGOPTIONS="-c search_path=travel_preview_3851"
    psql -X -v ON_ERROR_STOP=1 -d "$PGDATABASE" \
      -c 'CREATE SCHEMA IF NOT EXISTS travel_preview_3851'
    "$project_dir/.venv/bin/python" "$project_dir/manage.py" migrate --noinput
    "$project_dir/.venv/bin/python" "$project_dir/manage.py" seed_demo
    "$project_dir/.venv/bin/python" "$project_dir/manage.py" shell -c \
      'from apps.core.api import Status, TravelRequest; from apps.reports.api import dispatch; [dispatch(req) for req in TravelRequest.objects.filter(status=Status.APPROVED, reports__isnull=False).distinct()]'
    password_file="/home/ta/.local/share/travel-approval/preview-3851-password"
    if [[ ! -f "$password_file" ]]; then
      umask 077
      openssl rand -hex 24 > "$password_file"
    fi
    export PREVIEW_DEMO_PASSWORD="$(< "$password_file")"
    "$project_dir/.venv/bin/python" "$project_dir/manage.py" shell -c \
      'import os; from apps.core.models import User; p=os.environ["PREVIEW_DEMO_PASSWORD"]; users=list(User.objects.filter(username__startswith="DEMO-")); [u.set_password(p) for u in users]; [u.save(update_fields=["password"]) for u in users]'
    unset PREVIEW_DEMO_PASSWORD
    printf '预览 schema 就绪；以下演示账号共用同一密码（仅存于 %s）：\n' "$password_file"
    printf '  出差牵头人且可作出差人员：DEMO-INITIATOR\n'
    printf '  出差人员：DEMO-TRAVELER-1、DEMO-TRAVELER-2（与牵头人共 3 人）\n'
    printf '  费用审核员：DEMO-CHECKER\n'
    printf '  费用承担部门领导：DEMO-LEADER\n'
    printf '  成本人员（预算后台）：DEMO-COST-STAFF\n'
    printf '  系统管理员：DEMO-ADMIN\n'
    ;;
  serve)
    # DEBUG 关闭后 runserver 默认不提供静态文件，预览环境用 --insecure 继续服务 CSS/JS。
    exec "$project_dir/.venv/bin/python" "$project_dir/manage.py" runserver \
      --noreload --insecure 127.0.0.1:3851
    ;;
  *)
    printf '用法：bash %s setup|serve\n' "$0" >&2
    exit 2
    ;;
esac
