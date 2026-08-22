import os
from pathlib import Path

def load_dotenv(path=".env"):
    """
    加载 .env 环境变量。
    优先搜索：
    1. 当前目录及上级目录（寻找项目根目录的 .env）
    2. 包安装目录的根部（应对全局安装的情况）
    """
    search_paths = []
    
    # 1. 向上搜索当前工作目录
    try:
        curr = Path.cwd().resolve()
        search_paths.append(curr / path)
        for parent in curr.parents:
            search_paths.append(parent / path)
    except Exception:
        pass

    # 2. 搜索包源码根目录 (meow/../.env)
    try:
        pkg_root = Path(__file__).resolve().parent.parent.parent
        search_paths.append(pkg_root / path)
    except Exception:
        pass

    for env_path in search_paths:
        if env_path.exists() and env_path.is_file():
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
                            if key not in os.environ:
                                os.environ[key] = value
                return True
            except Exception:
                continue
    return False
