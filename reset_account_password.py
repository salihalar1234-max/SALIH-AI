"""Offline administrator recovery utility. Stop SALIH AI before using this command."""
from __future__ import annotations

import getpass

from .accounts import AccountStore
from .config import settings


def main() -> None:
    print("استعادة كلمة مرور حساب SALIH AI — أوقف الخادم أولاً.")
    username = input("اسم المستخدم: ").strip()
    first = getpass.getpass("كلمة المرور الجديدة (12 حرفاً على الأقل): ")
    second = getpass.getpass("أعد كلمة المرور: ")
    if first != second:
        print("كلمتا المرور غير متطابقتين.")
        raise SystemExit(2)
    store = AccountStore(settings.accounts_path)
    with store.connection() as con:
        row = con.execute("SELECT id,role,active FROM accounts WHERE username=? COLLATE NOCASE", (username,)).fetchone()
    if not row:
        print("لم يتم العثور على الحساب.")
        raise SystemExit(1)
    if row["role"] != "admin":
        print("هذه الأداة مخصصة لاستعادة حساب مدير فقط.")
        raise SystemExit(1)
    if not row["active"]:
        print("الحساب معطّل. فعّله من قاعدة الحسابات أو أنشئ مديراً آخر.")
        raise SystemExit(1)
    try:
        store.reset_password(row["id"], first)
    except ValueError as exc:
        print(str(exc))
        raise SystemExit(2) from exc
    print("تم تحديث كلمة المرور وإبطال جميع جلسات هذا الحساب.")


if __name__ == "__main__":
    main()
