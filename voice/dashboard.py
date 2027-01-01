#!/usr/bin/env python3
"""The dashboard's password and logins:

    .venv/bin/python dashboard.py --set-password      set (or change) the password, then restart server.py
    .venv/bin/python dashboard.py --logout-all        end every logged-in browser

The dashboard itself is the package dashboard/ (see its __init__.py); server.py starts it.
"""
from dashboard import main

if __name__ == "__main__":
    main()
