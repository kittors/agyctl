"""测试包：测试进程自己也用临时的 AGY_HOME，不读这台电脑的真实设置和记录（例如 lang 设成了中文）。"""
import atexit
import os
import shutil
import tempfile

_home = tempfile.mkdtemp(prefix="agy-tests-home-")
atexit.register(shutil.rmtree, _home, ignore_errors=True)
for _k in [k for k in os.environ if k.startswith("AGY_") and k != "AGY_WRITE_SHOTS"]:
    del os.environ[_k]
os.environ["AGY_HOME"] = _home
os.environ["AGY_OWN_LOGIN"] = "0"  # 测试不去动真实的登录
os.environ["LC_ALL"] = "en_US.UTF-8"
