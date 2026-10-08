from __future__ import annotations

import os

from app.llm import load_local_env
from app.product.store import ProductStore


def main() -> None:
    load_local_env()
    password = os.getenv("USER_INITIAL_PASSWORD", "demo-user-password")
    if len(password) < 8:
        raise SystemExit("USER_INITIAL_PASSWORD must contain at least 8 characters.")
    updated = ProductStore().reset_passwords_for_role("USER", password)
    print(f"Reset {updated} ordinary user passwords and invalidated their existing sessions.")


if __name__ == "__main__":
    main()
