import os
from pathlib import Path

def load_dotenv(path=".env"):
    env_path = Path(path)
    if not env_path.exists() or not env_path.is_file():
        return False
    
    try:
        with env_path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    key, value = line.split("=", 1)
                    key = key.strip()
                    value = value.strip()
                    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                        value = value[1:-1]
                    # .env configuration takes precedence unless already set in environment?
                    # Typically, we only set if not already present.
                    if key not in os.environ:
                        os.environ[key] = value
        return True
    except Exception:
        return False
