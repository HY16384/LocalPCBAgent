# Marp スライド生成方法・参照ファイル／画像の出どころ報告

本ドキュメントは、[slides_ja.md](./slides_ja.md)（および関連アセット・HTML/PDF出力）の生成方法と、作成時に参照したプロジェクト内ファイルおよび画像の出どころをまとめた記録です。

- **外部情報（インターネット）の使用:** なし（すべて本プロジェクト内のファイルおよび既存レンダリング画像のみを参照）
- **元データへの変更:** 既存の実験結果・画像ファイルは一切変更していません。

---

## 1. 成果物一覧

| ファイル | 役割 |
|---|---|
| [slides_ja.md](./slides_ja.md) | Marp スライド本体（全10枚・16:9・`default` テーマ・スピーカーノート付き） |
| [slides_ja.html](./slides_ja.html) | Marp CLI で生成した HTML プレビュー |
| [slides_ja.pdf](./slides_ja.pdf) | Marp CLI + Chrome で生成した PDF 出力 |
| [assets/pcb_basics.svg](./assets/pcb_basics.svg) | スライド2用：回路図と多層PCB断面の概念図（新規作成 SVG） |
| [assets/workflow_comparison.svg](./assets/workflow_comparison.svg) | スライド3用：従来型LLM vs ニューロ・シンボリック構成図（新規作成 SVG） |
| [assets/tof_s0_proposed.png](./assets/tof_s0_proposed.png) | スライド8左用：`tof` Seed 0 提案手法の銅配線図（トリミング＋注釈追記） |
| [assets/tof_s0_engine.png](./assets/tof_s0_engine.png) | スライド8右用：`tof` Seed 0 エンジン単独の銅配線図（トリミング＋注釈追記） |

---

## 2. 生成方法（再ビルド手順）

使用ツール: `@marp-team/marp-cli` v4.5.1（`@marp-team/marp-core` v4.4.0）

`presentation/` ディレクトリで以下を実行します。

```bash
cd /home/haya6174/Projects/LocalPCBAgent/presentation

# HTML生成（ローカル画像・HTML埋め込みを許可）
npx -y @marp-team/marp-cli slides_ja.md --html --allow-local-files -o slides_ja.html

# PDF生成（ローカルChromeを使用。AppArmor/sandbox制約のため CHROME_NO_SANDBOX=1 を指定）
CHROME_NO_SANDBOX=1 \
CHROME_PATH=/home/haya6174/.cache/backplane/chrome/155.0.8059.84/chrome-linux64/chrome \
  npx -y @marp-team/marp-cli slides_ja.md --html --allow-local-files --pdf -o slides_ja.pdf
```

> **補足:**
> - Firefox のヘッドレスモードはプロファイルフォルダが見つからず失敗したため、PDF・確認用 PNG の書き出しには上記 Chrome バイナリを使用しています。
> - PDF 生成時に別環境で実行する場合は、`CHROME_PATH` をその環境にインストール済みの Chromium / Google Chrome のパスに読み替えてください。
> - PNG で各スライドを書き出す場合は `--pdf -o slides_ja.pdf` を `--images png -o <出力先>/slide.png` に置き換えます。

### スライド8の比較画像（注釈付き PNG）の作成方法

Python (`Pillow`) と日本語フォント `Noto Sans CJK Bold` (`/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc`) を使用して、元画像（1400×1400 px）の基板領域 `(125, 330, 1400, 1170)` をトリミングし、枠・矢印・日本語ラベルを描画して保存しました。

- `tof_s0_proposed.png`: `MISO_1V8` 結線済み（未配線0）の緑枠・ラベル①、抵抗群 R3–R6 整列配置の青枠・ラベル②を追記
- `tof_s0_engine.png`: 未配線 `MISO_1V8` 破線部の赤枠・断線ラベル、外周迂回を指す橙ラベル・矢印を追記

### 最終結果（Phase 3 Step 4）追記時の更新箇所

1. [slides_ja.md](./slides_ja.md) スライド7のテーブル内の `[追記予定]` 行および点線枠の注記を実測値に差し替える。
2. 必要に応じてスライド8の比較画像を Step 4 の完全未知基板（`openair-max` / `royalblue54L`）の画像へ差し替える。
3. 上記の再ビルドコマンドで [slides_ja.html](./slides_ja.html) と [slides_ja.pdf](./slides_ja.pdf) を再生成する。

---

## 3. 参照したプロジェクト内ファイル・画像の出どころ

### 3.1 スライド構成・原稿のベース

| ファイル | 用途 |
|---|---|
| [slides_draft_ja.md](./slides_draft_ja.md) | 全10枚のスライド構成・表示テキスト・スピーカーノート原案 |
| [qa_prep_ja.md](./qa_prep_ja.md) | 想定Q&A・非専門家向け言い換え表現の確認 |

### 3.2 スライド8 比較画像の元データと対応確認元

| 成果物 / 確認内容 | 元ファイル |
|---|---|
| [assets/tof_s0_proposed.png](./assets/tof_s0_proposed.png) の元画像 | [runs/p3/blind/tof-block-s0/X-copper.png](../runs/p3/blind/tof-block-s0/X-copper.png)（`routing`＝提案手法） |
| [assets/tof_s0_engine.png](./assets/tof_s0_engine.png) の元画像 | [runs/p3/blind/tof-block-s0/Y-copper.png](../runs/p3/blind/tof-block-s0/Y-copper.png)（`engine`＝ローカル最適化エンジン単独） |
| 予備例の参照画像（テキスト言及のみ） | [runs/p3/blind/camera-block-s1/X-copper.png](../runs/p3/blind/camera-block-s1/X-copper.png) / [Y-copper.png](../runs/p3/blind/camera-block-s1/Y-copper.png) |
| X / Y と手法名の対応確認 | [runs/p3/blind/key.json](../runs/p3/blind/key.json) |
| ブラインド評価結果の確認 | [runs/p3/blind/ranking.txt](../runs/p3/blind/ranking.txt) |
| 白い破線（ターゲットネットのパッド間直線）と白枠配線の描画仕様確認 | [pcb_agent/render.py](../pcb_agent/render.py)（L360–L363 周辺） |

### 3.3 スライド4〜9 の数値・実験事実の照合元

| スライド | 内容 | 照合元ファイル |
|---|---|---|
| スライド4 | ローカルVLM視覚検証（`gemma4:12b`: 約263視覚トークン、`14/15 "none"`、`17/20` 常に `"B"`、`bonsai-2:27b`: 空き方向 `2/15`・交差 `8/15`） | [HANDOVER_NEON.md](../HANDOVER_NEON.md)（L26–L27） |
| スライド4 | Ollama レイテンシ急増（`10–13 s → 53–64 s`、約8kトークン / 画像5〜6枚） | [MILESTONE3_PROPOSAL.md](../MILESTONE3_PROPOSAL.md)（L32） |
| スライド4 | Held-out 5タスク結果（`Gemma+配線仕上げ` が単独勝利なし） | [STAGE1_RESULTS.md](../STAGE1_RESULTS.md)（L540–L558） |
| スライド5・6・7・10 | Phase 2 結果（ブラインド `5/6`、数値スコア一致 `9/16 = 56%`、所要2〜12分、平均コスト、配線仕上げ `3/3`） | [PHASE2_PLAN.md](../PHASE2_PLAN.md)（L107–L153） |
| スライド7・8 | Phase 3 Step 2 結果（`camera` / `tof` 4/4全勝、`$1.35`/ブロック、未配線数・ビア数） | [PHASE3_PLAN.md](../PHASE3_PLAN.md)（L101–L120） |
| スライド7・9 | Phase 3 Step 4 設定（`openair-max` (`protector`) / `royalblue54L_feather` (`nrf-core`)、予算上限 `$13`、暗記チェック方針） | [PHASE3_STEP4_PLAN.md](../PHASE3_STEP4_PLAN.md)（L9–L85） |

---

## 4. 新規作成図版について

以下の2点はプロジェクト内画像を流用せず、概念説明用に新規作成した SVG 図版です。

- [assets/pcb_basics.svg](./assets/pcb_basics.svg): [slides_draft_ja.md](./slides_draft_ja.md) スライド2の比喩（回路図＝路線図、多層PCB断面＋ビア＝エレベーター穴、チップ横のコンデンサ）を可視化
- [assets/workflow_comparison.svg](./assets/workflow_comparison.svg): [slides_draft_ja.md](./slides_draft_ja.md) スライド3の比較（従来型LLM直出力 vs ニューロ・シンボリック＋トランザクション検証）を可視化
