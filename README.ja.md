# Kilnyard

[![CI](https://github.com/youichi-uda/kilnyard/actions/workflows/ci.yml/badge.svg)](https://github.com/youichi-uda/kilnyard/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/youichi-uda/kilnyard)](https://github.com/youichi-uda/kilnyard/releases) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) ![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)

> 文章の指示から、ゲームで使える 3D アセットまで。使い慣れた AI で、工程ごとに人が止めて確かめる。

![Kilnyard のデモ: Blender で宝箱を作り、「蓋をもう少し丸く」で v2 になり、Painter でテクスチャ、Godot で表示、最後に確認シート](docs/media/kilnyard-demo.gif)

*45 秒の動画（1920x1080 と 1080x1080）は [v0.1.0 のリリース](https://github.com/youichi-uda/kilnyard/releases/tag/v0.1.0) にあります。
どのコマも、実際の通しの中で各アプリのスクリーンショット機能から撮ったものです（[examples/video](examples/video/)）。*

[English README](README.md)

Kilnyard は、DCC アプリをまたいで小さなアセットパイプラインを動かす **1 つの MCP サーバー** です。

```
文章 ──► Blender（ローポリ・UV）──► Substance 3D Painter（ベイク・PBR）──► Godot（取り込み・ORM マテリアル）
           │ 止まる: 画像と検品           │ 止まる: プレビューと検品          │ 止まる: エディタの画像
           └─ 人:「蓋をもう少し丸く」─► v2（v1 は残る。チェックポイントから戻す）
                                                                             └─► 確認シートと manifest.json
```

ハブは各アプリの MCP サーバーを子プロセスとして起動し（ハブはそれらの MCP クライアント）、順番、ファイルの受け渡し、
検品、記録を受け持ちます。AI クライアント（Claude Code、Claude Desktop など MCP に対応したもの）から見えるのは、
ハブの 11 個のツールだけです。

## できること

- **工程ごとに人が承認する。** 各工程は確認用の画像と検品結果を出して待ちます。`stage_revise` で言葉を添えて差し戻し、
  `stage_approve` で次へ進みます。MCP の elicitation に対応したクライアントなら、ハブが直接たずねます。
- **チェックポイントと巻き戻し。** 版の前後で `.blend` のコピー、Painter の `.spp`、Godot フォルダのバックアップを
  保存します。差し戻すとそこから `v2` を始め、`v1` も残ります。
- **アセットごとの manifest.json。** アダプタ、サーバーとアプリの版、入出力ファイルすべての sha256、チェックポイント、
  検品結果、メモ、承認、ツール呼び出しの記録。ハブの外でファイルが変わると、承認の前と次の工程の前に気づきます。
- **確認シート。** すべての工程と版を 1 枚の PNG に。検品結果と差し戻しのメモも入ります。
- **検品。** 三角形数、UV、メッシュ 1 つ。メートル単位の大きさ、上の向き、法線の向き。テクスチャセット、名前、
  解像度、ORM のチャンネル、法線マップの形式。
- **生成サービスは使わない。** LLM はクライアントのもの。何も送信・収集しません。

## 必要なもの

| 工程 | アプリ | MCP サーバー |
|---|---|---|
| model | Blender 4.0+ | [Blender MCP Pro](https://y1uda.itch.io/blender-mcp-pro) 1.3.x、**または** 公式の [Blender Lab MCP](https://projects.blender.org/lab/blender_mcp)（Blender 5.1+、下の「制限」を参照） |
| texture | Adobe Substance 3D Painter 11.0+ | [Painter MCP Pro](https://y1uda.itch.io/painter-mcp-pro) 1.4.0+（公式の MCP はない） |
| engine | Godot 4.4–4.7 | [Godot MCP Pro](https://y1uda.itch.io/godot-mcp-pro) 1.19.0+（公式の MCP はない） |

MCP Pro の各サーバーは itch.io で別売りです。Painter MCP Pro 1.3.x と Godot MCP Pro 1.18.x でも動きますが、
その場合ハブは古いやり方（テクスチャだけの書き出しなし、構図を合わせたプレビューなし、取り込み待ちはハブ側）を使い、
manifest に記録します。Adobe・Blender・Godot のバイナリは含みません。

Python 3.10 以上。Windows 11 で実機確認、CI では Linux でもテストを実行します。

## インストールと設定

```bash
git clone https://github.com/youichi-uda/kilnyard.git
cd kilnyard
python -m venv .venv
.venv/Scripts/pip install -e .        # Linux/macOS: .venv/bin/pip install -e .
cp examples/hub.example.toml hub.toml
```

`hub.toml` には、各 MCP サーバーの場所（Blender MCP Pro の `server.py`、Painter MCP Pro を展開したフォルダ、
Godot MCP Pro の `server/build/index.js`）、作業フォルダ、Godot のプロジェクトを書きます。`${VAR}` は環境変数から
読みます。例は [examples/hub.example.toml](examples/hub.example.toml)、説明は [英語の README](README.md#configure-hubtoml)。

アプリの起動:
1. **Blender**: Blender MCP Pro のアドオンを有効にし、N パネル → **BM Pro** → **Start Server**。
2. **Painter**: リモートスクリプトを有効にして起動（`--enable-remote-scripting`）。
3. **Godot**: `[godot] project_dir` のプロジェクトを開き、Godot MCP Pro のプラグインを有効に（サーバーと同じ版のアドオン）。

Blender・Painter・Godot のサーバーは AI クライアントに登録しません。ハブが `hub.toml` から起動します。

## AI クライアントへの登録

**Claude Code**

```bash
claude mcp add kilnyard -e KILNYARD_CONFIG=C:/path/to/hub.toml -- C:/path/to/kilnyard/.venv/Scripts/kilnyard
```

**Claude Desktop**（`claude_desktop_config.json`、*設定 → 開発者 → 構成を編集*）

```json
{
  "mcpServers": {
    "kilnyard": {
      "command": "C:/path/to/kilnyard/.venv/Scripts/kilnyard.exe",
      "env": { "KILNYARD_CONFIG": "C:/path/to/hub.toml" }
    }
  }
}
```

あとは例えば「古い木の宝箱を Godot 用に作って。鉄の帯と錠前、角は擦り減っている。工程ごとに止まって」と頼みます。
「蓋をもう少し丸く」→ `stage_revise`、「OK」→ `stage_approve`、と Godot と確認シートまで進みます。
ツールの一覧と作業フォルダの中身は [英語の README](README.md#tools) にあります。

## 制限と、まだ確かめていないこと

- **実機確認は Windows 11 のみ**: Blender 5.2.3 + Blender MCP Pro 1.3.3、Substance 3D Painter 12.2 + Painter MCP Pro
  1.4.0、Godot 4.5.1 + Godot MCP Pro 1.19.0。ほかの版・ほかの OS で実アプリとは試していません。
- **テクスチャセットは 1 つ**。2 つ目以降は警告して無視します。1 つのメッシュに 2 つの素材を使うときは Painter の
  マスクで塗り分けます（デモは頂点カラーから焼いた ID マップを使用）。
- **公式 Blender Lab MCP のアダプタは実機で動かしていません**。起動コマンドと戻り値の形は未確認です。
- **MCP の elicitation** は Claude Code / Claude Desktop で未確認です。使えない場合、承認は「AI クライアント経由」と
  記録され、人が本当に OK と言ったかをハブは確かめられません。
- モデルのメッシュは 1 つ。Godot MCP Pro の `add_mesh_instance` は `.glb` の最初のメッシュだけを使います。
- 子サーバーが落ちたら次の呼び出しで起動し直しますが、Blender がファイルを開き直して切れた接続の自動再接続はありません。
- 確認画像のライトは各エディタの既定のままです。
- Unreal・Unity・Marmoset Toolbag などは未対応です。

## 使い方の前提

1. **自分の PC で、自分のライセンスで、自分の指示で動かす。** クラウドサービスではなく、第三者の作業を請け負う
   サービスとして使ってはいけません。
2. **出力を AI の学習に送る機能はありません。** ハブは何も収集・送信しません。
3. **Adobe・Marmoset のバイナリ、SDK、プリセットは含みません。**
4. **無人で回すものではありません。** どの工程も人を待ちます。

## スクリプトのガードは安全の保証ではない

コードを実行するツール（Blender・Painter の `execute_python`、Godot の `execute_editor_script` など）は、ハブが
**静的に**確かめてから渡し、ファイルの削除・移動、ネットワーク、プロセスの起動、`exec`/`eval`、作業フォルダと
Godot プロジェクトの外への書き込みを止めます。これは事故を防ぐシートベルトで、**サンドボックスではありません**。
すり抜ける書き方はあります（テストにも明記）。バックアップを取り、信頼できない指示やファイルには使わないでください。
詳しくは [SECURITY.md](SECURITY.md)。

## ライセンス

MIT。[LICENSE](LICENSE) を参照。Blender MCP Pro・Painter MCP Pro・Godot MCP Pro は別製品で、それぞれのライセンスに
従います。
