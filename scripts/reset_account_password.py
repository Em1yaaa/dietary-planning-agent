"""重置产品库里的账号口令（管理员在演示前忘密码时用）。

用法：
    .venv/Scripts/python.exe scripts/reset_account_password.py --username admin
    .venv/Scripts/python.exe scripts/reset_account_password.py --username admin --password 'demo-admin-password'
    .venv/Scripts/python.exe scripts/reset_account_password.py --list

不指定 --password 时，admin 用 ADMIN_INITIAL_PASSWORD（默认 demo-admin-password），
普通用户用 USER_INITIAL_PASSWORD（默认 demo-user-password），与 seed_accounts 保持一致。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.product.models import UserAccount  # noqa: E402
from app.product.security import hash_password, verify_password  # noqa: E402
from app.product.store import ProductStore  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="重置产品库账号口令")
    parser.add_argument("--username", help="账号名，例如 admin")
    parser.add_argument("--password", help="新口令；不填则按角色取默认值")
    parser.add_argument("--list", action="store_true", help="只列出账号，不修改")
    args = parser.parse_args()

    store = ProductStore()
    with Session(store.engine) as session:
        accounts = list(session.scalars(select(UserAccount).order_by(UserAccount.id)))
        if args.list or not args.username:
            for account in accounts:
                print(f"{account.id:<12} {account.username:<12} {account.role:<8} {account.status}")
            print(f"共 {len(accounts)} 个账号；用 --username 指定要重置的账号。")
            return

        account = next((item for item in accounts if item.username == args.username), None)
        if account is None:
            print(f"没有找到账号：{args.username}")
            raise SystemExit(1)

        if args.password:
            password = args.password
        elif account.role == "ADMIN":
            password = os.getenv("ADMIN_INITIAL_PASSWORD", "demo-admin-password")
        else:
            password = os.getenv("USER_INITIAL_PASSWORD", "demo-user-password")

        if verify_password(password, account.password_hash):
            print(f"{account.username} 的口令已经是目标值，未改动。")
            return
        account.password_hash = hash_password(password)
        session.commit()
        print(f"已重置 {account.username}（{account.role}）的口令：{password}")


if __name__ == "__main__":
    main()
