"""Database connection settings shared by regression tests and benchmarks."""

import os


def connection_options():
    keys = ("USER", "PASSWORD", "HOST", "PORT", "SOCKET")
    # Choose one complete profile, so a legacy password or socket cannot leak into it.
    legacy = any("TEST_DB_" + key in os.environ for key in keys)
    canonical = any("DB_TEST_" + key in os.environ for key in keys)
    prefix = "TEST_DB_" if legacy and not canonical else "DB_TEST_"
    user = os.environ[prefix + "USER"]
    password = os.environ.get(prefix + "PASSWORD", "")
    socket = os.environ.get(prefix + "SOCKET")
    if socket:
        return {"user": user, "password": password, "unix_socket": socket}
    return {"user": user, "password": password, "host": os.environ.get(prefix + "HOST", "127.0.0.1"),
            "port": int(os.environ.get(prefix + "PORT", "3306"))}


def backend_environment(options):
    return {
        "DB_USER": options["user"], "DB_PASSWORD": options["password"],
        "DB_HOST": options.get("host", "127.0.0.1"), "DB_PORT": str(options.get("port", 3306)),
        "DB_SOCKET": options.get("unix_socket", ""),
    }
