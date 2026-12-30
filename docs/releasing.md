# リリースの手順

confcut は、タグ（`vX.Y.Z`）と GitHub リリースで版を区切って配っています。使う人はタグを指定して入れるので（[README のインストール](../README.md#インストール)）、`main` にマージしただけでは使う人の手元は変わりません。

## 版の上げ方

0.x のあいだは次のように上げます。

- **マイナー版（0.2.0 → 0.3.0）**: 動きが変わる変更を含むとき。たとえば設定の既定値の変更、設定項目の名前や意味の変更、出力ファイルの名前や形の変更、サブコマンドやオプションの削除など、使う人が設定を書き足さないと前と同じ結果にならないもの
- **パッチ版（0.2.0 → 0.2.1）**: それ以外の直しや、前と同じ結果のまま使える追加だけのとき

版は `pyproject.toml` の `version` だけに書きます。`confcut.__version__` と `confcut --version` は、インストールしたときの `pyproject.toml` の版を、パッケージの情報から読みます。

## 手順

1. 版を上げる PR を作る
   - `pyproject.toml` の `version` を上げ、`uv lock` で `uv.lock` も合わせる（CI は `uv sync --locked` なので、合わせないと落ちます）
   - `CHANGELOG.md` に `## [X.Y.Z]` の節を足し（`## [Unreleased]` の節があれば、その見出しを `## [X.Y.Z]` に変える）、前の版からの変更を書く。動きが変わる点は、元に戻すやり方と一緒に「動きが変わる点」に書く。この節はそのままリリースのノートになるので、リンクは相対パスではなく `https://github.com/magcho/confcut/blob/vX.Y.Z/...` の形で書く
   - README のインストール手順のタグ（`@vX.Y.Z`）を新しい版に書きかえる（テストで `pyproject.toml` の版と合っているか確かめています）
2. PR をマージする
3. マージしたコミットにタグを付けて push する

   ```bash
   git fetch origin
   git tag -m "vX.Y.Z" vX.Y.Z origin/main
   git push origin vX.Y.Z
   ```

   - `-m` を付けて、メッセージ付き（注釈付き）のタグにします。git の設定でタグに署名する（`tag.gpgsign = true`）ようにしていると、`-m` がないとメッセージを書くエディタが開くか、`fatal: no tag message?` で止まります。署名の設定があれば、このコマンドで署名付きのタグになります。リリースのワークフローは、どちらの形のタグでも動きます（v0.2.0 は署名付きのタグで作りました）

4. タグの push で `.github/workflows/release.yml` が動き、`CHANGELOG.md` のその版の節をノートにした GitHub リリースができる
   - マージしてからタグを push するまでのあいだは、README に書いたタグがまだありません。間を空けずに push してください
   - タグと `pyproject.toml` の `version` が合わないとき、`CHANGELOG.md` にその版の節がないか中身が空のときは、リリースを作らずに失敗します。版や CHANGELOG を直す PR をマージし、タグを消して（`git push origin :refs/tags/vX.Y.Z` と `git tag -d vX.Y.Z`）から、手順 3 をやり直してください

タグを指定して入れても、依存は `uv.lock` ではなく入れた時点の新しい版になります（`uv.lock` の版は CI で確かめています）。

ノートを手元で確かめるには、`python3 .github/scripts/release_notes.py vX.Y.Z` を動かします。
