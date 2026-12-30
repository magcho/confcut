"""confcut: カンファレンス録画をセッションごとに切り出すツール"""
from importlib.metadata import PackageNotFoundError, version

# 版は pyproject.toml の version だけに書き、ここではインストールされたパッケージの情報から読む
try:
    __version__ = version("confcut")
except PackageNotFoundError:  # インストールせずにソースから直接読み込んだとき
    __version__ = "0+unknown"
