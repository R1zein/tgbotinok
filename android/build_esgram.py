"""Apply Esgram and run the requested Gradle task with the bot's Telegram app ID."""
import os
from pathlib import Path
import re
import subprocess
import sys

from dotenv import dotenv_values


def main():
    if len(sys.argv) < 3:
        raise SystemExit("Usage: build_esgram.py TELEGRAM_CHECKOUT GRADLE_TASK [ARGS...]")
    root = Path(sys.argv[1]).resolve()
    here = Path(__file__).resolve().parent
    configs = (os.environ, dotenv_values(here / ".env", interpolate=False),
               dotenv_values(here.parent / ".env", interpolate=False))
    for config in configs:
        app_id = (config.get("API_ID") or "").strip()
        app_hash = (config.get("API_HASH") or "").strip()
        if not (app_id or app_hash):
            continue
        if (not re.fullmatch(r"[1-9][0-9]{0,9}", app_id) or int(app_id) > 2147483647
                or not re.fullmatch(r"[a-fA-F0-9]{32}", app_hash)):
            raise SystemExit("Invalid or incomplete API_ID/API_HASH pair.")
        break
    else:
        raise SystemExit("Set API_ID and API_HASH or supply android/.env.")
    owner = next((cfg["ESGRAM_OWNER_ID"] for cfg in configs if cfg.get("ESGRAM_OWNER_ID")), "0")
    subprocess.run([sys.executable, str(here / "apply_esgram.py"), str(root)], check=True,
                   env=dict(os.environ, ESGRAM_OWNER_ID=owner))
    if os.name == "nt":
        java_home = os.environ.get("JAVA_HOME")
        java = str(Path(java_home) / "bin/java.exe") if java_home else "java"
        wrapper = [java, "-classpath", str(root / "gradle/wrapper/gradle-wrapper.jar"),
                   "org.gradle.wrapper.GradleWrapperMain"]
    else:
        wrapper = [str(root / "gradlew")]
    subprocess.run([*wrapper, *sys.argv[2:]], cwd=root, check=True,
                   env=dict(os.environ, API_ID=app_id, API_HASH=app_hash))


if __name__ == "__main__":
    main()
