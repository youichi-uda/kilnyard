# v0.1 の状態（2026-12-07）

## 確かめたこと

| 項目 | 結果 | 根拠 |
|---|---|---|
| テスト | 73 件成功、1 件は任意実行（実サーバーのスキーマ照合、実行して成功） | `pytest` |
| 通し（モック） | 宝箱の題材で 文章 → model v1 →「蓋をもう少し丸く」→ v2 → 承認 → texture → engine → 確認シート、まで成功 | `tests/test_pipeline_e2e.py`、`examples/mock-run/` |
| 子サーバーとの通信 | モックの子サーバーは本物の stdio MCP（FastMCP）。ハブ本体も stdio の MCP サーバーとして起動して確認 | `tests/test_server.py` |
| 実サーバーのツール名・引数名 | Painter MCP Pro 1.3.2（default モード 158 ツール）と Godot MCP Pro 1.18.1（190 ツール）を子として起動し、ハブが呼ぶツール・引数がすべて実在することを確認。アプリは起動していない | `tests/test_real_schemas.py` |
| 検品を実データで | Painter の実出力 `painter-mcp-demo-barrel/export/Untitled.glb`（1,628 三角形）を読めた。スケールは合格、原点が底でない・内向きの面が 35% で警告（樽の内側の面と判断できる範囲） | `tests/test_checks.py::test_real_painter_glb_readable` |

## 企画書 §14 の 10・11

- **10: Painter の `export_for_godot`**（`SubstancePainter/server/tools/engine_export.py`）
  - Painter に Godot 用の既定プリセットはない。次の順に探す: `glTF PBR Metal Roughness` → `Unreal Engine (Packed)` → `Unreal Engine 4 (Packed)` →（Godot の名前 2 つ）→ 最後は `PBR Metallic Roughness`。
  - 実際の出力（`painter-mcp-demo-barrel/export/`、glTF プリセット）: `DefaultMaterial_baseColor.png`、`DefaultMaterial_normal.png`、`DefaultMaterial_occlusionRoughnessMetallic.png`（2048px、8bit RGB）と、メッシュの `Untitled.glb` / `.gltf` / `.bin`。
  - **ORM はまとまっている**（R=AO、G=Roughness、B=Metallic）。名前の頭はテクスチャセット名（`DefaultMaterial`）で、素材名ではない。
  - 代わりに Unreal (Packed) が選ばれると、法線は DirectX になる。PBR Metallic Roughness だと ORM はなく、Roughness / Metallic が別ファイル。ハブはどれでも中立名（`<id>_BaseColor/Normal/ORM.png`、法線は OpenGL）にそろえる（緑の反転、ORM への詰め直し）。
- **11: Godot MCP Pro の再インポート**（`godot_mcp_pro/mcp`）
  - 専用の取り込みツールはない。`reload_project` は `EditorFileSystem.scan()` を呼んで**すぐ返る**（取り込みの完了は待たない）。シーン保存・スクリプト作成などの一部のコマンドも内部で `scan()` を呼ぶ。
  - ハブは `reload_project` のあと、`.godot/imported/<ファイル名>-*.md5` の更新を見て取り込み完了を待つ（120 秒で打ち切り、途中で 1 回だけ再スキャン）。
  - `set_material_3d` はテクスチャのチャンネル指定（ORM の R/G/B）と AO を設定できないため、ハブはマテリアル `.tres` を自分で書く。

## 公式 MCP（Blender Lab）

- アダプタは持った（`adapters/blender.py` の `BlenderOfficialAdapter`）。リポジトリ（projects.blender.org/lab/blender_mcp）の `readme_tools.rst` と `execute_blender_code.py` を読んで、`execute_blender_code(code)`・戻り値は変数 `result`・Blender 側は TCP 9876、と確かめて書いた。
- 公式には書き出しのツールがないので、書き出し・チェックポイント・スクショはすべて bpy のコードで行う（ハブ自身が書いたコードはガードを通さない）。
- **未確認**: 起動コマンド（README が 404 で読めなかった）、実際の戻り値の形、スクショ用のコードが公式の実行環境で動くか。

## 実機での通し（2026-12-07）

Blender 5.2.3 LTS（Blender MCP Pro 1.3.3）・Substance 3D Painter（Painter MCP Pro、default モード）・Godot 4.5.1（Godot MCP Pro 1.18.x）を起動し、宝箱を最後まで通した。ハブは stdio の MCP サーバーとして起動し、`examples/real-run/drive.py` が AI クライアントの代わりにツールを呼んだ。画面と manifest は `examples/real-run/`。

| 工程 | 結果 |
|---|---|
| model v1 | 276 三角形、0.80×0.57×0.54 m。書き出し（glb は Y-up、fbx）とチェックポイント（`save_as_mainfile(copy=True)`）が 5.2 で通った。`orient.normals` が警告（外向き 88%。帯と錠前が箱に重なっているため）。`import subprocess` を含むスクリプトはガードが止めた。 |
| 人の修正「蓋をもう少し丸く」→ v2 | `stage_revise` がアドオンのソケット経由で `open_mainfile` を呼び、接続は切れなかった。v2 は 372 三角形。承認。 |
| texture v1 | FBX から `create_project` → ベイク（17 秒）→ スマートマテリアル → `export_for_godot`。選ばれたプリセットは **glTF PBR Metal Roughness**。2048px、ORM は R=AO 平均 0.48 / G=Roughness 0.79 / B=Metallic 0.00、法線の青の平均 0.98。検品はすべて合格。承認。 |
| engine v1 | 失敗: Godot のプラグインが、起動したばかりのサーバーにまだつながっていなかった。→ ハブで最大 60 秒待つように直した。 |
| engine v2 | 取り込み・マテリアル・シーンは成功。ただしスクショに Godot の「アセットを(再)インポート中」ダイアログが重なった。差し戻し。 |
| engine v3 | 失敗: `create_scene(force=true)` が、エディタで開いているシーンを上書きしない（`Refusing to save open scene`）。→ ハブで、開いているシーンを使い回してノードだけ入れ替えるように直した。 |
| engine v4 | 4 ファイル取り込み、`material_override` に ORM マテリアル、シーン保存、スクショ。承認。確認シートも作れた。 |

確かめられたこと（前の版で「未確認」だったもの）:
- `.godot/imported/<file>-<hash>.md5` の形式は `source_md5="..."` と `dest_md5="..."`。ハブの判定どおりだった。
- uid なしの `.tres`（ext_resource は path のみ）は警告なく読めた。法線マップも法線として取り込まれた。
- `get_viewport_screenshot(filepath)` はファイルを書く。ただし最初は 3D ビュー全体（物が小さい）→ ハブがスクショ前にフレーミングするようにした。
- `save_project_as` / `save_project_copy` は動いた。Painter の巻き戻し（`close_project` → `open_project`）は今回は使っていない。
- 検品のしきい値は宝箱で妥当（三角形・寸法とも余裕あり）。法線の警告は「重なった部品」で出るので、警告どまりにしているのは正しい。

## 実機での通し 2 回目（2026-12-07、修正版の MCP Pro）

Painter MCP Pro と Godot MCP Pro は、まだ出していない修正版（ブランチ `kilnyard-fixes` の worktree）を使った。Godot のテスト用プロジェクトのアドオンも同じ版にした。結果と画像は `examples/real-run-2/`。

- model: v1 → 差し戻し → v2。Blender の撮影距離を 1.2 倍にした後の画像で、物全体が大きく写る。
- texture: `export_for_godot(textures_only, normal_format="opengl")` でメッシュは出ず、応答の `normal_format` をハブが使った。`list_texture_sets` の channels も取れた。**Painter の差し戻し（`close_project` → `open_project(v1/result.spp)` → `save_project_as(v2/start.spp)`）も実機で通った。**
- texture v1 のプレビュー: Painter のウィンドウが（この通しとは別の操作で）最小化されていて、`PrintWindow` が失敗。サーバーが画面の切り取りに切り替え、**別のアプリの画面が写った**。画像は差し替え、例には入れていない。Painter 側（Windows では画面の切り取りに切り替えない）とハブ側（画面の切り取りは捨てる）の両方で直した。v2 は 3D ビューだけの 1280×720（元は 1162×654 で少し拡大）。
- engine: `wait_for_editor` → `wait_for_import`（2.2 秒）→ `set_material_3d(orm_texture, target="override", save_path)` → `focus_node(three_quarter)` → `get_editor_screenshot(source="viewport_3d")`。古いやり方に戻る場面はなかった。保存された `.tres` はハブが中身を確かめた（metallic 1.0、チャンネル B/G、AO 有効）。
- 閉じる前の `get_unsaved_state` は 4.5 でもタブの印から `unsaved_scenes: []` を返した。

まだ確かめていないこと:
1. Blender Lab 公式 MCP: 上の「未確認」のとおり。
2. MCP の elicitation（承認をハブから人に直接たずねる）。drive.py は elicitation に対応していないので、承認は「AI クライアント経由」で記録された。Claude Code / Claude Desktop では未確認。
3. Godot の `create_scene(force)` が開いているシーンを上書きするか。2 回目はエラーなく通ったが、そのときシーンが開いていたかは記録していない。
4. `GODOT_MCP_EXCLUSIVE` / `GODOT_MCP_PROJECT` で、別のサーバーとの接続が本当に切れるか（ハブはつながったが、別のサーバーの側は見ていない）。
5. Painter の `frame_yaw` / `frame_pitch`（斜めからの構図）。試そうとしたときにまたウィンドウが最小化されていて撮れなかった。
6. 録画。今回もスクショのみ。

## MCP Pro 側に足りない機能（各リポジトリでの作業）

Painter と Godot の項目の多くは、ブランチ `kilnyard-fixes`（未リリース）で直っていて、2 回目の通しで動いた。各項目の【】がその状態。ハブは新しいツールがあれば使い、なければ（または期待どおりでなければ）元のやり方に戻って manifest に記録する（`[adapters.*] new_tools = false` で元のやり方に固定）。

修正版の上で、実機で見つかった不具合（どちらも `kilnyard-fixes` に commit 済み、push なし）:
- Godot アドオン: `wait_for_import` の `var done := ...` が型を推論できず、**アドオン全体が読み込めなかった**（`de173f2`）。4.4.1 / 4.5.1 / 4.6.2 / 4.8 beta5 で読み込めることを確かめた。
- Painter: `take_viewport_screenshot` が、ウィンドウ最小化時に画面の切り取りへ切り替えて**別のアプリの画面を保存した**（`6f32869`）。Windows ではその切り替えをやめた。

### Blender MCP Pro
1. `execute_python` が例外のとき `{"stdout","stderr","error": traceback}` を返し、MCP の `isError` も `status: "error"` も立てない。クライアントが失敗を成功と取り違える。→ `isError` を立てるか `status:"error"` を返す。（ハブ側で検出して回避済み）
2. `.blend` の別名保存（コピー）と開き直しの専用ツールがない。ハブは `execute_python` で `save_as_mainfile(copy=True)` / `open_mainfile` を呼んでいる。→ `save_blend_copy(path)`、`open_blend(path)` があると安全（開き直し後の接続維持も含めて）。
3. ツールが分類ごとの遅延登録（`enable_tools`）で、子として使う側は `BLENDER_MCP_PRO_EAGER=1` が要る。README に「他ツールから呼ぶとき」として書くとよい。
4. 三角形数・UV の有無などを 1 回で返す検品用ツール（`analyze_mesh` は非多様体などが中心）。ハブは glb を自分で読むので必須ではない。
5. （実機で発見）MCP の `serverInfo.version` が `1.30.0`（MCP SDK の版）になっていて、製品の版（1.3.3）ではない。→ `FastMCP(..., version=...)` に製品の版を渡す。
6. （実機で発見）スクショ前に 3D ビューを物に合わせるツールがない。ハブは `execute_python` で `view3d.view_selected` を呼んでいる。→ `frame_object(name)` か、`get_viewport_screenshot` に `frame` 引数。

### MCP Pro for Painter
1. `export_for_godot` の応答に、法線の向き（OpenGL / DirectX）と ORM の有無が入っていない。プリセット名から推測している。→ `normal_format`、`packed_orm` を応答に入れる。可能なら法線の向きを引数で固定できるようにする。【修正版で動いた】
2. glTF プリセットでは、テクスチャと一緒にメッシュ（`Untitled.glb/.gltf/.bin`）も書き出される。テクスチャだけ欲しい場合に選べるとよい。【修正版の `textures_only` で動いた】
3. 出力名がテクスチャセット名（`DefaultMaterial_...`）になる。素材名を頭に付ける引数があるとよい（ハブは名前を付け替えている）。
4. `take_render_preview` が default モードにない（full のみ）、かつ 12.0.2 では非対応。確認画像はビューポートのスクショに頼っている。
5. （実機で発見）`take_viewport_screenshot` の画像が縦長（329×1258）で、レイアウトの一部しか写らない。→ 3D ビューだけを決まった大きさで撮るオプション。【修正版で動いた。ただしウィンドウが最小化されていると撮れない（エラーになる）】
6. （実機で発見）glTF プリセットで書き出されるメッシュの名前がプロジェクト名（`start.glb/.gltf/.bin`）になる。2 と同じく、テクスチャだけを書き出せるとよい。
7. （実機で発見）`list_texture_sets` の `channels` が空（`[]`）で返る。【修正版で直った】
8. （実機で発見）ORM の R（AO）が 0 に近い島が多い。部品が箱に食い込んでいる形のせいと思われる（ベイクの設定の問題ではない可能性が高い）。Painter 側の修正ではなく、モデル側の注意として README に書く候補。

### Godot MCP Pro
1. 取り込み専用のツールがない。`reload_project` は取り込み完了を待たない。→ `import_files(paths, wait=true)` か `get_import_status(paths)`。（ハブは `.godot/imported` を見て待っている）【修正版の `wait_for_import` で動いた】
2. `set_material_3d` で、テクスチャのチャンネル指定（`metallic_texture_channel` など）と AO テクスチャが設定できない。→ `orm_texture` 引数。（ハブは `.tres` を直接書いている）【修正版で動いた】
3. `add_mesh_instance(mesh_file=*.glb)` は glb の**最初のメッシュだけ**を使う。複数オブジェクトのモデルは欠ける。→ glb のシーンごと置くツール（`add_scene_instance` が glb に使えるかは未確認）。
4. `execute_editor_script` の保護で `ResourceSaver.save` が止まるため、マテリアルを作って保存するには `allow_unsafe_editor_io` が要る。ハブはこのフラグを通さない方針。→ マテリアルを `.tres` に保存する専用ツール。【修正版の `save_path` で動いた】
5. 3D ビューを指定ノードに合わせるツールがない（`set_editor_camera` の引数は未確認）。`get_editor_screenshot` はエディタ全体を撮る。→ `focus_node(path)` と、3D ビューだけを撮るオプション。【修正版で動いた】
6. （実機で発見）`create_scene(force=true)` が、エディタで開いているシーンを上書きしない（`Refusing to save open scene`）。`force` の説明と合わない。→ 開いているシーンを閉じてから作り直すか、説明に書く。（ハブは使い回しで回避）【修正版でエラーは出なくなったが、上書きされた場面は未確認】
7. （実機で発見）エディタのプラグインは 6505〜6514 を最大 30 秒の間隔で探すため、起動したばかりのサーバーにはしばらくつながらない。その間のツール呼び出しはすぐ `not connected` で失敗する。→ サーバー側で接続を数秒待つ、または `wait_for_editor(timeout)`。（ハブは再試行で回避）【修正版の `wait_for_editor` で動いた】
8. （実機で発見）1 つのエディタが、別のセッションの MCP Pro サーバー（6505）とハブの子（6506）の両方につながる。2 つのクライアントが同じエディタを同時に操作できてしまう。→ 接続先を 1 つに絞る設定か、少なくとも接続中のサーバーを一覧できるツール。【修正版に `GODOT_MCP_EXCLUSIVE` / `GODOT_MCP_PROJECT`。効き目は未確認】
9. （実機で発見）取り込みが終わった直後のスクショに「アセットを(再)インポート中」ダイアログが写ることがある。→ `get_editor_screenshot` に、取り込み中は待つオプション。【修正版。2 回目はダイアログは写らなかった】
10. （実機で発見）`get_unsaved_state` の `unsaved_scenes` は Godot 4.7 以上でしか値が入らない（4.5 では null）。閉じる前の確認に使えない。【修正版でタブの印から読めた】

## 残っている作業

- 録画（45 秒動画の素材）。今回は工程ごとのスクショのみ（`examples/real-run/`）。録画はしていない。
- 修正版の MCP Pro のリリース（版の更新・zip・公開は各リポジトリの作業）。ハブの `supported` の版表記もそれに合わせる。
- Blender Lab 公式 MCP を実際に動かして、起動コマンドと戻り値を確かめる。
- 子サーバーが落ちたときの再起動（今は次の呼び出しで起動し直すが、Blender の開き直しで切れた接続の自動再接続は未実装）。
- テクスチャセットが複数の素材（v0.1 は 1 セットのみ。2 セット目以降は警告して無視）。
- 確認画像のライト（今はエディタの既定のライト）。Painter の斜めの構図。
- 製品名は Kilnyard に決定し、改名と LICENSE（MIT）は済み。残りは README の購入リンクとバンドル。
- 公開前: GitHub Actions、PyPI 公開（`uvx` で 1 行起動）、Windows 以外での動作確認（今は Windows でだけ実行）。
- v0.2: Toolbag の確認レンダー、Unreal（公式 UE 5.8 MCP と Unreal MCP Pro）。v0.3: Unity、ComfyUI。
- ガードの強化（`importlib` 経由などのすり抜けは既知。README とテストに明記済み）。
- 承認の確かさ: elicitation に対応しないクライアントでは、人が本当に OK と言ったかをハブは確かめられない（manifest に「AI クライアント経由」と残す）。
