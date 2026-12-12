"""Create a fresh Compose environment without overwriting existing settings."""
from pathlib import Path
from secrets import token_hex

if __name__ == "__main__":
    data = Path(".env.example").read_text()
    for key in ("POSTGRES_PASSWORD", "TARGET_PASSWORD", "ANALYST_PASSWORD", "INTERNAL_TOKEN"):
        data = data.replace(f"{key}=\n", f"{key}={token_hex(24)}\n")
    path = Path(".env")
    path.touch(mode=0o600, exist_ok=False)
    path.write_text(data)
    print("Created .env for this checkout")
