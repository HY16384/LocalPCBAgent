---
marp: true
theme: default
size: 16:9
paginate: true
footer: "AIエージェントによるPCB自動レイアウトについて"
style: |
  section {
    font-family: "Noto Sans CJK JP", "Hiragino Kaku Gothic ProN", "Yu Gothic", sans-serif;
    background-color: #ffffff;
    color: #1f2937;
    font-size: 20px;
    line-height: 1.5;
    padding: 40px 56px 52px 56px;
    display: flex;
    flex-direction: column;
    justify-content: flex-start !important;
  }
  section.lead {
    justify-content: center !important;
    text-align: left;
    padding: 60px 72px;
  }
  section.lead h1 {
    font-size: 38px;
    line-height: 1.3;
    color: #0f172a;
    border-bottom: none;
    padding-bottom: 0;
    margin-bottom: 16px;
  }
  section.lead p.subtitle {
    font-size: 22px;
    color: #1d4ed8;
    font-weight: 600;
    margin-top: 0;
    margin-bottom: 36px;
  }
  section.lead p.meta {
    font-size: 18px;
    color: #475569;
    margin-bottom: 40px;
  }
  section.lead .hook {
    border-left: 4px solid #1d4ed8;
    background: #f8fafc;
    padding: 14px 20px;
    font-size: 20px;
    color: #1e293b;
    border-radius: 0 6px 6px 0;
  }
  h1 {
    font-size: 28px;
    color: #0f172a;
    border-bottom: 2px solid #e2e8f0;
    padding-bottom: 8px;
    margin-top: 0;
    margin-bottom: 18px;
  }
  h2 {
    font-size: 20px;
    color: #1e40af;
    margin: 0 0 8px 0;
  }
  ul {
    margin: 6px 0;
    padding-left: 1.25em;
  }
  li {
    margin-bottom: 6px;
  }
  code {
    background: #f1f5f9;
    color: #0f172a;
    padding: 1px 5px;
    border-radius: 4px;
    font-size: 0.88em;
  }
  footer {
    font-size: 12px;
    color: #94a3b8;
    left: 56px;
    bottom: 18px;
  }
  section::after {
    font-size: 13px;
    color: #64748b;
    right: 56px;
    bottom: 18px;
  }
  .grid-2 {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 20px;
    margin-top: 10px;
  }
  .grid-3 {
    display: grid;
    grid-template-columns: 1fr 1fr 1fr;
    gap: 16px;
    margin-top: 10px;
  }
  .card {
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 14px 16px;
    font-size: 17px;
    line-height: 1.45;
  }
  .card.danger {
    background: #fef2f2;
    border-color: #fca5a5;
  }
  .card.primary {
    background: #eff6ff;
    border-color: #93c5fd;
  }
  .card.success {
    background: #f0fdf4;
    border-color: #86efac;
  }
  .card-title {
    font-size: 17px;
    font-weight: 700;
    color: #0f172a;
    margin-bottom: 6px;
  }
  .stat {
    font-size: 26px;
    font-weight: 700;
    color: #b91c1c;
    margin: 4px 0 8px 0;
  }
  .stat.blue {
    color: #1d4ed8;
  }
  .callout {
    background: #f8fafc;
    border-left: 4px solid #1d4ed8;
    padding: 10px 16px;
    margin-top: 14px;
    font-size: 17px;
    border-radius: 0 6px 6px 0;
  }
  .callout.todo {
    background: #fffbeb;
    border: 1.5px dashed #d97706;
    border-left: 5px solid #d97706;
    border-radius: 6px;
    color: #78350f;
  }
  table {
    display: table !important;
    width: 100% !important;
    border-collapse: collapse;
    font-size: 15.5px;
    margin-top: 6px;
  }
  th {
    background: #f1f5f9;
    color: #0f172a;
    font-weight: 700;
    text-align: left;
    padding: 8px 10px;
    border-bottom: 2px solid #cbd5e1;
    white-space: nowrap;
  }
  td {
    padding: 8px 10px;
    border-bottom: 1px solid #e2e8f0;
    vertical-align: top;
  }
  tr.todo-row td {
    background: #fffbeb;
    color: #92400e;
    border-bottom: 1.5px dashed #f59e0b;
  }
  .diagram-wrap {
    text-align: center;
    margin: 4px 0 10px 0;
  }
  .diagram-wrap img {
    max-width: 100%;
    height: auto;
  }
  .fig-box {
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 10px;
    background: #f8fafc;
  }
  .fig-box.win {
    border-color: #16a34a;
    background: #f0fdf4;
  }
  .fig-box.mid {
    border-color: #2563eb;
    background: #eff6ff;
  }
  .fig-box.lose {
    border-color: #dc2626;
    background: #fef2f2;
  }
  .badge.mid { background: #dbeafe; color: #1e40af; }
  .fig-box img {
    width: 100%;
    border-radius: 4px;
    display: block;
    margin: 6px 0;
  }
  .fig-cap {
    font-size: 15px;
    line-height: 1.4;
    margin-top: 6px;
  }
  .badge {
    display: inline-block;
    font-size: 13px;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 4px;
    margin-right: 6px;
  }
  .badge.ok { background: #dcfce7; color: #166534; }
  .badge.ng { background: #fee2e2; color: #991b1b; }
  .badge.wip { background: #fef3c7; color: #92400e; }
  .small-list {
    font-size: 17px;
    line-height: 1.45;
  }
  .small-list li {
    margin-bottom: 5px;
  }
  /* Slide 2: Editable HTML+SVG diagram */
  .pcb-diagram {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    margin: 4px 0 12px 0;
  }
  .pcb-panel {
    background: #f8fafc;
    border: 1.5px solid #cbd5e1;
    border-radius: 10px;
    padding: 10px 14px 8px 14px;
    text-align: center;
  }
  .pcb-panel.right {
    border-color: #1d4ed8;
  }
  .pcb-panel-title {
    font-size: 17px;
    font-weight: 700;
    color: #0f172a;
    margin-bottom: 4px;
  }
  .pcb-mid-arrow {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    color: #334155;
    font-size: 14px;
    font-weight: 700;
    min-width: 82px;
  }
  .pcb-mid-arrow .arrow-glyph {
    font-size: 30px;
    line-height: 1;
    color: #475569;
    margin-top: 2px;
  }
  .art-box {
    position: relative;
    margin: 0 auto;
  }
  .art-box img {
    display: block;
    width: 100%;
    height: 100%;
  }
  .art-lbl {
    position: absolute;
    font-size: 13px;
    font-weight: 700;
    line-height: 1.2;
    white-space: nowrap;
    transform: translate(-50%, -50%);
  }
  .art-lbl.left {
    transform: translate(0, -50%);
  }
  .art-lbl.via-tag {
    transform: translate(0, -50%);
    background: #fffbeb;
    border: 1.5px solid #d97706;
    color: #92400e;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 13px;
  }
  /* Slide 3: Pure HTML/CSS editable workflow comparison */
  .flow-stack {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin: 2px 0 12px 0;
  }
  .flow-panel {
    border-radius: 10px;
    padding: 10px 16px 12px 16px;
    border: 1.5px solid #cbd5e1;
    background: #f8fafc;
  }
  .flow-panel.ng {
    background: #fef2f2;
    border-color: #fca5a5;
  }
  .flow-panel.ok {
    background: #eff6ff;
    border-color: #93c5fd;
  }
  .flow-heading {
    font-size: 15px;
    font-weight: 700;
    margin-bottom: 8px;
  }
  .flow-panel.ng .flow-heading { color: #991b1b; }
  .flow-panel.ok .flow-heading { color: #1e40af; }
  .flow-row {
    display: flex;
    align-items: stretch;
    gap: 8px;
  }
  .flow-box {
    flex: 1;
    background: #ffffff;
    border: 1.5px solid #94a3b8;
    border-radius: 6px;
    padding: 8px 10px;
    text-align: center;
    display: flex;
    flex-direction: column;
    justify-content: center;
  }
  .flow-panel.ng .flow-box { border-color: #dc2626; }
  .flow-panel.ok .flow-box { border-color: #1d4ed8; }
  .flow-box.narrow { flex: 0.65; }
  .flow-box.wide { flex: 1.45; }
  .flow-box.result-ng {
    background: #fee2e2;
    border-color: #dc2626;
  }
  .flow-box.result-ok {
    background: #dcfce7;
    border-color: #0f766e;
  }
  .flow-box-title {
    font-size: 14.5px;
    font-weight: 700;
    color: #0f172a;
    line-height: 1.3;
  }
  .flow-box.result-ng .flow-box-title { color: #991b1b; }
  .flow-box.result-ok .flow-box-title { color: #065f46; }
  .flow-box-sub {
    font-size: 12.5px;
    color: #475569;
    margin-top: 2px;
    line-height: 1.3;
  }
  .flow-arrow {
    display: flex;
    align-items: center;
    font-size: 20px;
    font-weight: 700;
    color: #475569;
  }
  .flow-panel.ng .flow-arrow { color: #dc2626; }
  .flow-panel.ok .flow-arrow { color: #1d4ed8; }
  /* Slide 3: Real KiCad schematic & board view */
  .kicad-card {
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 10px 12px;
    background: #f8fafc;
    display: flex;
    flex-direction: column;
  }
  .kicad-canvas {
    border-radius: 6px;
    border: 1px solid #cbd5e1;
    background: #ffffff;
    height: 410px;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
    padding: 6px;
    box-sizing: border-box;
  }
  .kicad-canvas.dark {
    background: #0f111a;
    border-color: #1e293b;
  }
  .kicad-canvas img {
    width: 100%;
    height: 100%;
    object-fit: contain;
    display: block;
  }
---

<!-- _class: lead -->
<!-- _paginate: false -->
<!-- _footer: "" -->

# AIエージェントによる<br>PCB自動レイアウトについて

<p class="subtitle">Local LLM・ツール・モデルの組み合わせの比較から見えたこと</p>

<p class="meta">[氏名] ／ [所属] ／ [発表日]</p>

<div class="hook">
  LLMを使って効率的かつ高品質な配置配線を実現できるか？
</div>

<!--
本日は、AIエージェントを使ってプリント基板（PCB）の自動レイアウトを検証したプロジェクトについて発表します。
最初にPCB設計の基本と実際のKiCadの画面を簡単に確認したあと、当初立てた「LLMを専用ツールで制約する」設計方針、ローカルLLMで直面した壁、そして最後に行った「ツール制約システム vs モデル単体 vs 探索エンジン単体」の直接対決から得られた意外な結論をお話しします。
-->

---

# 基板(PCB)設計の基本

<div class="pcb-diagram">
  <div class="pcb-panel">
    <div class="pcb-panel-title">① 回路図</div>
    <div class="art-box" style="width: 440px; height: 210px;">
      <img src="assets/pcb_schematic_art.svg" alt="回路図のイラスト">
      <span class="art-lbl" style="left: 83px; top: 103px; font-size: 16px; color: #1d4ed8;">IC (U1)</span>
      <span class="art-lbl" style="left: 196px; top: 56px; color: #dc2626;">電源 (+3.3V)</span>
      <span class="art-lbl" style="left: 196px; top: 116px; color: #2563eb;">信号線</span>
      <span class="art-lbl" style="left: 274px; top: 101px; color: #0f766e;">C1</span>
      <span class="art-lbl" style="left: 242px; top: 195px; font-size: 12px; color: #475569;">GND</span>
      <span class="art-lbl" style="left: 330px; top: 134px; font-size: 14px; color: #334155;">R1</span>
    </div>
  </div>

  <div class="pcb-mid-arrow">
    <span>配置・配線</span>
    <span class="arrow-glyph">→</span>
  </div>

  <div class="pcb-panel right">
    <div class="pcb-panel-title">② 多層基板の断面</div>
    <div class="art-box" style="width: 490px; height: 210px;">
      <img src="assets/pcb_section_art.svg" alt="多層基板の断面イラスト">
      <span class="art-lbl" style="left: 111px; top: 46px; font-size: 15px; color: #ffffff;">IC (U1)</span>
      <span class="art-lbl" style="left: 220px; top: 55px; font-size: 13px; color: #ffffff;">C1</span>
      <span class="art-lbl left" style="left: 30px; top: 90px; font-size: 12px; color: #ffffff;">表層 (F.Cu)</span>
      <span class="art-lbl left" style="left: 30px; top: 136px; font-size: 12px; color: #1e293b;">内層 (GND等)</span>
      <span class="art-lbl left" style="left: 30px; top: 182px; font-size: 12px; color: #ffffff;">裏層 (B.Cu)</span>
      <span class="art-lbl via-tag" style="left: 364px; top: 46px;">ビア (Via)<br><span style="font-size: 11px; font-weight: 500;">層をつなぐ穴</span></span>
    </div>
  </div>
</div>

<div class="grid-3">
  <div class="card">
    <div class="card-title">① 回路図 vs. ボード図</div>
    回路図は設計図　ボード図は、実際の物理的な配置を決定する
  </div>
  <div class="card">
    <div class="card-title">② 多層構造とビア</div>
    同じ層で線は交差できない
    → 多層構造を持つ基板を使い、各層を接続するビアで上下接続（少ないほど良い）
  </div>
  <div class="card">
    <div class="card-title">注意点: ただ繋げればいいわけではない</div>
    <ul class="small-list">
      <li>製造するために満たさなくてはいけないルールがある（配線間の距離など）</li>
      <li>電気的特性・熱特性も考慮する必要がある</li>
      <li>(見た目の良さも割と大事)</li>
    </ul>
  </div>
</div>

<!--
まず最初に、PCB設計で押さえておきたい基本用語を簡単に確認します。
1つ目、回路図とボード図（レイアウト）の違いです。回路図はどの部品のどのピン同士をつなぐかを示す設計図で、今回扱うボード図の設計では、その回路を実際の基板上に物理的に配置し、銅の配線を引いていきます。
2つ目、多層構造とビアです。同じ層では配線同士が交差できないため、基板は複数の層で構成されており、層同士を上下につなぐ穴を「ビア」と呼びます。ビアは少ないほど良い設計とされます。
3つ目、ただ全ての線を繋げば終わりではありません。工場で製造するためのルール（DRC：配線間隔や部品の重なり禁止など）を守る必要があり、さらにコンデンサをICの近くに置くといった電気的特性・熱特性や、全体の整い具合も考慮する必要があります。
-->

---

# 実際のKiCadでの設計例（回路図とボード図）

<div class="grid-2" style="margin-top: 4px;">
  <div class="kicad-card">
    <div class="card-title">① 回路図（Schematic）</div>
    <div class="kicad-canvas">
      <img src="assets/kicad_rp2350_sch.svg" alt="KiCad 回路図の例（RP2350_80QFN_minimal）">
    </div>
    <div class="fig-cap">
      部品同士の電気的な接続関係を記述（対象：<code>RP2350_80QFN_minimal</code>）
    </div>
  </div>

  <div class="kicad-card">
    <div class="card-title">② ボード図（PCB Layout）</div>
    <div class="kicad-canvas dark">
      <img src="assets/kicad_rp2350_pcb.svg" alt="KiCad ボード図の例（RP2350_80QFN_minimal）">
    </div>
    <div class="fig-cap">
      赤＝表層配線 ／ 青＝裏層配線 ／ 丸＝ビア
    </div>
  </div>
</div>

<!--
こちらが、今回の検証でも使用しているオープンソースCADソフト「KiCad」上の実際のデータ例です（Raspberry Pi RP2350 の最小構成基板）。
左側が回路図で、中央のマイコンや周囲のコンデンサ・フラッシュメモリ・ピンヘッダがどのピン同士でつながるかが書かれています。
右側がそれを実際の基板に落とし込んだボード図です。赤い線が表層の銅配線、青い線が裏層の銅配線で、交差を避けるためにビアを使って表と裏を行き来しています。中央のICのすぐ周りに小さなコンデンサが密集して並んでいる点も実際の基板設計の特徴です。
-->

---

# 今回の実験の設計思想

<!-- フロー図もHTMLで直接記述しているため、このファイルのテキストを書き換えるだけで編集できます -->
<div class="flow-stack">
  <div class="flow-panel ng">
    <div class="flow-heading">既存手法の例: LLMにCADファイルを直接編集させる</div>
    <div class="flow-row">
      <div class="flow-box narrow">
        <div class="flow-box-title">LLM</div>
      </div>
      <div class="flow-arrow">→</div>
      <div class="flow-box wide">
        <div class="flow-box-title">KiCadファイルを直接編集</div>
        <div class="flow-box-sub">数万行のテキストから座標や配線を直接出力</div>
      </div>
      <div class="flow-arrow">→</div>
      <div class="flow-box wide result-ng">
        <div class="flow-box-title">部品の重なり・ショート・未配線が起きやすい</div>
        <div class="flow-box-sub">製造ルールをテキスト指示だけで守りきれない</div>
      </div>
    </div>
  </div>

  <div class="flow-panel ok">
    <div class="flow-heading">今回の構成： LLMが検証付きツールを呼び出す</div>
    <div class="flow-row">
      <div class="flow-box">
        <div class="flow-box-title">LLM (VLM) </div>
        <div class="flow-box-sub">配置や配線の方針を指示</div>
      </div>
      <div class="flow-arrow">→</div>
      <div class="flow-box wide">
        <div class="flow-box-title">配置・自動配線ツール</div>
        <div class="flow-box-sub">部品配置ツール / 自動配線ツール (KRT)</div>
      </div>
      <div class="flow-arrow">→</div>
      <div class="flow-box">
        <div class="flow-box-title">自動チェック</div>
        <div class="flow-box-sub">KiCad DRC ＋ 物理制約の検証</div>
      </div>
      <div class="flow-arrow">→</div>
      <div class="flow-box result-ok">
        <div class="flow-box-title">問題なければ採用</div>
        <div class="flow-box-sub">違反・悪化時はロールバック</div>
      </div>
    </div>
  </div>
</div>

<div class="grid-2">
  <div class="card danger">
    <div class="card-title">既存手法のよくある(あった)問題点</div>
    <ul class="small-list">
      <li><strong>CADのデータを直接読み書きが下手:</strong> 数万行のKiCadファイルを直接編集させることになり、うまくいかないことが多い</li>
      <li><strong>物理的な制約の考慮不足:</strong> テキスト指示だけで製造ルールを守ったり、配線を綺麗にしたりするのが難しい</li>
      <li><strong>自動配線頼みの限界:</strong> 部品配置が悪いと、
      遠回りな配線・無駄なビア・未配線が残る</li>
    </ul>
  </div>
  <div class="card primary">
    <div class="card-title">今回の実験： LLMとスクリプトを上手く組み合わせる</div>
    <ul class="small-list">
      <li><strong>LLMに生データを触らせない</strong></li>
      <li>スクリプトベースのツール（<strong>KiCadが提供するDRC</strong> ＋ <strong>Rust製A*自動配線ツール KiCadRoutingTools</strong> ＋ <strong>自作の制約検証システム(Python)</strong>）を用意してLLMがそれらを呼び出す形に</li>
      <li>1手ごとに自動検証し、制約を違反したり、配線が悪化したりした場合はロールバック</li>
    </ul>
  </div>
</div>

<!--
では、今のLLMをそのままPCB設計に使うとどうなるでしょうか。
KiCadという設計ソフトのファイルは数万行のテキストですが、LLMに座標を直接書かせると、部品同士が重なったり配線がショートしたりします。逆に、既存の自動配線ソフトに丸投げしても、部品の置き方が悪いと遠回りだらけになり、線がつながらない「未配線」が残ります。
そこで今回の実験では、「LLMには生の銅配線を一切触らせない」という設計原則を採りました。LLMは「この部品群をチップの横にまとめて置く」といった高水準の指示だけを出し、実際の配置判定・配線・公式DRCによる製造チェックはすべて決定論的なプログラムが担当します。ルール違反や悪化が起きれば自動で元の状態に巻き戻すため、絶対に壊れた基板を出力しない仕組みです。
-->

---

# 壁① — ローカルLLMで直面した限界

**当初の仮説:** 部品配置 ⇄ 配線は何度もループを回す必要がある → コスト削減のため、Localの小型VLM（`gemma4:12b-it-qat`、`bonsai-2:27b`など）を使えばいいのでは？

 → **厳しいことが分かった**

<div class="grid-2" style="margin-top: 14px;">
  <div class="card danger">
    <div class="card-title">① 画像から位置関係を正しく読めない</div>
    <ul class="small-list">
      <li>見やすい専用画像を使い、単発の視覚テストを実施</li>
      <li><code>gemma4:12b</code> は「部品を置ける空きスペースの方向」を聞く質問で15問中14問「なし」と誤答</li>
      <li>2つの配置案を見比べて綺麗な方を選ばせるテストでも、20問中17問で常に2枚目を選び、順番を入れ替えても答えが変わらない</li>
      <li>よりサイズの大きい <code>bonsai-2:27b</code> でも空きスペース判定問題は <strong>2/15</strong>、配線の交差判定は <strong>8/15</strong>程度</li>
    </ul>
  </div>
  <div class="card danger">
    <div class="card-title">② 実タスクで単純なプログラムに勝てない</div>
    <ul class="small-list">
      <li>未知基板5課題で <code>gemma4:12b</code> の成績を比較したところ、部品を単純に近づけるプログラムやランダム探索に1度も勝てず</li>
      <li>履歴に画像が溜まると応答が遅くなる問題は会話リセットで回避し、画像表現も改善したが、その後の検証でもランダムな再配置を上回れなかった</li>
      <li>位置関係を把握できないまま同じ失敗や細かい移動を繰り返し、実用的な配置改善に至らなかった</li>
    </ul>
  </div>
</div>

<!--
ここからは、実際に実験してぶつかった壁をお話しします。
当初はコストを抑えるため、手元のMac上で動くローカルの小型VLM（gemma4:12b や bonsai-2:27b）を使ってレイアウトを改善する計画でした。
しかし検証を進めると、2つの本質的な壁に突き当たりました。
1つ目は、画像から位置関係を正しく読み取れないことです。見やすい専用画像を作って単発の視覚テストを行ったところ、gemma4:12b は空きスペースの方向を15問中14問で「なし」と誤答し、2つの配置案を見比べて綺麗な方を選ばせるテストでも20問中17問で常に2枚目を選びました。2つの順番を入れ替えても回答が変わりません。27Bモデルの bonsai-2:27b でも空きスペース判定は15問中2問しか正解できず、精度を上げようと思考モードをオンにすると単発でも2分超のタイムアウトになりました。
2つ目は、実際のレイアウト課題での結果です。未知基板5課題では、部品を単純に近づけるプログラムやランダム探索に1度も勝てませんでした。なお、履歴に画像が溜まると遅くなる問題自体は会話リセットで回避し画像表現も改善しましたが、その後の検証でもランダムな再配置を上回ることはできませんでした。
-->

---

# 壁② — Frontierモデルの使い方を比較し、次の仮説へ

ローカル VLMが難しかったため、**Frontierモデル** （Claude Opus 5.6を使用）を使う方針に切り替え、2つの方法を比較した

<div class="grid-2" style="margin-top: 12px;">
  <div class="card danger">
    <div class="card-title"><span class="badge ng">方法A</span>モデルがルールを書き、探索プログラムが配置・配線</div>
    手法
    <ul class="small-list">
      <li>Frontierモデルに物理的制約や禁止エリアなどを書かせ、それを元に焼きなまし法を用いた探索プログラムで45分かけて配置・配線</li>
      <li>改善が見られなくなったら切り上げるようにしていた</li>
    </ul>
    結果
    <ul class="small-list">
      <li>「このコンデンサをピンのすぐ横に置く」といった配置の意図がルール越しでは伝わらず、意図通りのレイアウトにならなかった</li>
      <li>未知の基板6課題の比較で右の手法に劣った</li>
      <li>早く切り上げた場面はなかった</li>
      <li>コストは$0.12〜$0.61程度だった</li>
    </ul>
  </div>
  <div class="card success">
    <div class="card-title"><span class="badge ok">方法B</span>モデルが専用ツールで直接配置＋スクリプトで配線仕上げ</div>
    手法
    <ul class="small-list">
      <li>複数の部品をまとめて動かせる配置ツールを用意し、モデル自身が基板画像を見ながら直接配置</li>
      <li>配置後は部品を動かさず、ローカルのスクリプトで配線長やビア数を詰めて仕上げる</li>
    </ul>
    結果
    <ul class="small-list">
      <li>方法Aに <strong>5勝1敗</strong></li>
      <li><strong>2〜12分</strong>で終了した</li>
      <li>コストは約$0.33〜$0.77だった</li>
      <li>高密度な基板でも性能は落ちなかった</li>
    </ul>
  </div>
</div>

<div class="callout" style="margin-top: 16px;">
  <strong>この結果から生まれた仮説：</strong><br>
  ルールに任せるより、Frontierモデル自身に直接操作させた方が品質も速度も大きく向上した<br>
  → <strong>専用ツールを使わせるよりも、モデル単体にファイル編集含め全て任せた方が良いのか…？</strong>
</div>

<!--
ローカルの小型VLMが難しかったため、次にFrontierモデルであるClaudeを使う方針に切り替え、2つの使い方を比較しました。
方法Aは、Claudeに制約ルールや配置禁止エリアだけを書かせ、実際の配置と配線はローカルの探索プログラムに45分かけて任せる方法です。しかし、ルール越しでは「どの部品をどのピンの横に置きたいか」という意図がうまく伝わらず、望ましい配置になりませんでした。
一方の方法Bは、複数の部品をまとめて動かせる専用ツールを用意し、Claude自身が画像を見ながら直接配置して、最後の配線の仕上げだけをローカルのスクリプトで行う方法です。こちらは6課題中5課題で方法Aを上回り、時間も2〜12分、コストも1ブロック1ドル未満に収まりました。
ここで大きな疑問が生まれました。モデルに直接操作させるほど結果が良くなるのであれば、「そもそも専用ツールで動きを縛らず、Frontierモデル単体にKiCadファイルを直接編集させた方がさらに良いのではないか？」という仮説です。
-->

---

# レイアウトの「良さ」をどう評価したか

| 評価の観点 | 確認する項目 | 評価方法 |
| --- | --- | --- |
| **1. 製造・動作の必須条件** | ・全て配線済みであること<br>・新たな製造ルール違反がないこと<br>・指定した電気的制約の違反がないこと | Pythonスクリプトによる自動チェック |
| **2. 配線の効率とコスト** | ・総配線長（mm）<br>・ビアの数<br>・実行時間とAPI利用料金 | プログラムによる自動計測 |
| **3. 見た目の質と実用性** | ・部品の並びが整理されているか<br>・コンデンサなど重要な部品がICの近くにあるか<br>・配線に無駄な遠回りがないか | どちらの手法の結果かを隠して2つを見比べた<br> |

<!--
ここで、レイアウトの「良さ」をどう評価しているかを説明します。私たちは3つの観点で評価を行っています。
1つ目は、製造・動作のための必須条件です。未配線が0本であること、新たなDRCエラーや電気的制約の違反が0件であることを、KiCadの公式DRCとPythonスクリプトで自動チェックします。
2つ目は、配線の効率とコストです。総配線長やビアの数、実行時間、API利用料金を自動で計測します。
3つ目は、見た目の質と実用性です。実はPhase 2の先行検証で、配線長やビア数から自動計算したスコアと、目視のブラインド評価が一致したのは16ペア中9回、56%しかありませんでした。配線を数ミリ短くするために、本来ICの近くに置くべきコンデンサを離してしまうケースがあるためです。
そこで、どちらの手法で作ったかを完全に隠して見比べるブラインド評価を併用しています。
-->

---

# 検証結果：モデル単体 vs ツール+モデル vs ツール単体

先の仮説を検証するため、専用ツールを与えずファイル直接編集＋`kicad-cli drc` のみで解かせる **モデル単体** を加え、未知の3基板・全5課題で3手法を比較した。

| 評価項目（未知3基板・5課題の集計） | **モデル単体** | ツール+モデル | ツール単体 |
| --- | --- | --- | --- |
| **目視評価での1位獲得** | **5 / 5** | 0 / 5（ツール単体に対しては5/5勝） | 0 / 5 |
| **未配線ゼロの達成** | **5 / 5** | 4 / 5 | 3 / 5 |
| **追加のDRCエラー** | **0件** | **0件** | **0件** |
| **配線幅ルール違反数** | **0 / 5** | 2 / 5 | 2 / 5 |
| **平均所要時間** | **9.2分** | 43.4分 | 49.0分 |
| **平均APIコスト** | **$1.92** | **$1.90** | $0.00 |
| **平均配線長**（※） | **150.7 mm** | 174.7 mm | 187.0 mm |

<div class="callout" style="margin-top: 10px; font-size: 16.5px;">
  結果：
  <ul class="small-list">
    <li>評価は全5課題で — モデル単体 ＞ ツール+モデル ＞ ツール単体 になった</li>
    <li>モデル単体は他二つよりも約5倍も高速だった</li>
    <li>APIのコストはモデル単体とツールの組み合わせであまり変わらなかった</li>
  </ul>
  <span style="font-size: 14px; color: #475569;">※ 平均配線長は、ツール側に未配線が残ったドローン基板を除く4課題の平均</span>
</div>

<!--
先ほどの仮説を確かめるため、専用ツールを一切与えず、隔離したフォルダ内でKiCadファイルを直接編集し、kicad-cliのDRCだけで確認する「モデル単体」を用意しました。これをツール制約システムと探索エンジン単体の3手法で、未知の3基板・全5課題を使って比較しました。
結果は予想を超えるもので、全5課題で「Bare Claude ＞ ツール制約システム ＞ エンジン単体」という一貫した順位になりました。
Bare Claudeは全5課題で未配線ゼロ・追加のDRCエラーゼロ・配線幅ルールもすべて遵守し、所要時間は平均9.2分とツール制約システムの約4.7倍高速でした。APIコストも約1.9ドルとほぼ変わらず、配線長も平均14%短くなっています。
-->

---

# 実際の例の比較：なぜ モデル単体 が上回ったのか

<div class="grid-3" style="margin-top: 2px;">
  <div class="fig-box win">
    <div class="card-title"><span class="badge ok">1位</span>モデル単体</div>
    <img src="assets/prot_s0_bare.png" style="max-height: 295px; object-fit: contain;" alt="モデル単体によるprotector s0の配置">
    <div class="fig-cap">
      <strong>168.4 mm・7ビア・未配線0</strong><br>
      <strong>9分</strong> ／ <strong>$1.91</strong><br>
      抵抗とコンデンサがICの横に2列で整列し、線がほとんど交差していない
    </div>
  </div>
  <div class="fig-box mid">
    <div class="card-title"><span class="badge mid">2位</span>ツール+モデル</div>
    <img src="assets/prot_s0_system.png" style="max-height: 295px; object-fit: contain;" alt="ツール+モデルによるprotector s0の配置">
    <div class="fig-cap">
      207.7 mm・10ビア・未配線0<br>
      44分 ／ $2.15<br>
      全体はまとまっているが、<code>R9</code> が上に離れているのと、配置がやや不揃い
    </div>
  </div>
  <div class="fig-box lose">
    <div class="card-title"><span class="badge ng">3位</span>ツール単体</div>
    <img src="assets/prot_s0_engine.png" style="max-height: 295px; object-fit: contain;" alt="ツール単体によるprotector s0の配置">
    <div class="fig-cap">
      217.1 mm・6ビア・未配線0<br>
      49分 ／ $0<br>
      部品の向きや位置が散らばっていて、長い迂回が発生
    </div>
  </div>
</div>

<div class="callout" style="margin-top: 10px; font-size: 16.5px;">
  <strong>モデル単体 が上回った理由：</strong> 座標を目分量で手書きするのではなく、<strong>自ら小さなPythonスクリプトを書いてパッド・配線の座標を正確に解析し、整列した配置とビアの少ない配線を計算して <code>kicad-cli drc</code> で高速に修正</strong>していた。
</div>

<!--
実際の配置図で3手法を並べて比較します。4層基板 openair-max の保護回路ブロック（16部品・15ネット）の結果です。
左のBare Claudeは、中央のICの左側にコンデンサと抵抗が2列で綺麗に整列し、水色の接続線もほぼ交差していません。配線長は168.4mmで最も短く、所要時間も9分でした。
なぜ、当初「直接編集は失敗しやすい」と考えていたモデル単体がここまで良い結果を出したのでしょうか。
実行ログを見ると、Bare Claudeは生の座標を手書きしていたのではなく、自分で小さなPythonスクリプトを書いて周囲のパッドや配線の座標を正確に取得し、整列配置と直線配線を計算してkicad-cliのDRCで高速に検証・修正していました。良かれと思って作った専用ツールの方が、結果的にモデルの柔軟な進め方を縛っていたことが分かりました。
-->

---

# そういえば

Anthropicから出ているドキュメント [Unhobbling agent harnesses](https://claude.dev/blog/unhobbling-agent-harnesses/) にて、ハーネスが逆にモデルの性能を落としうることが指摘されていた

> Agent harnesses need to balance adding structure with getting out of Claude’s way.
>
> Harness engineering often involves adding structure, such as prescriptive instructions, to patch model limitations or fix observed agent failures. But, as Claude gets more capable, it’s important to get out of Claude’s way by removing structure that is no longer helpful ... (略)

→ 今回自作したハーネスの自由度が少なく、かえってモデルの制約になっていたと考えられる

---

# 考えられる改善点について

<div class="grid-2" style="margin-top: 10px;">
  <div class="card">
    <h2>適用範囲について</h2>
    <ul class="small-list">
      <li>実験は基板の一区画に限定して行ったため、大規模かつ素子の配置密度が高い設計についても同様かは未検証</li>
      <li>特に高密度の基板に対しては配置の綺麗さ等の曖昧さが減って、アルゴリズムベースの手法の方が効率的にできる可能性が高いような気もする</li>
      <li>目視評価は完全なブラインドではない（5課題中4課題で、評価者が過去に見た基板を見分けられた）</li>
      <li>ドローン基板の1課題では、配置可能領域の設定バグがツール側に不利に働いた</li>
    </ul>
  </div>
  <div class="card primary">
    <h2>考えられる改善点</h2>
    <ul class="small-list">
      <li><strong>モデルが生成するようなスクリプトに近い自由度を持ちつつ、さらに高速でtoken効率よく処理ができるようなハーネスにする</strong></li>
      <li><strong>ローカルLLMを学習させて、作業の一部を肩代わりできるようにする</strong></li>
    </ul>
  </div>
</div>

<!--
この結果にはいくつか注意点と限界もあります。
まず、protectorとnrf-coreの比較は過去の実験で見た基板の特徴が分かったため完全なブラインドではありませんでしたが、配線長が13〜20%短いなど数値面でも明確な差がありました。またドローン基板では、ツール側の領域設定バグで不利になった点と、Bare Claudeが製造費の上がるパッド内ビアを4箇所使っていた点があります。さらに16部品を超える規模や基板全体、高速差動ペアはまだ検証できておらず、モデル単体は基板ファイル全体を読むためプライバシー面の配慮も必要です。
これらを踏まえ、今後は専用ツールで操作を縛るのではなく、隔離環境内での直接編集を中核にしつつ、対象外の誤変更拒否やDRC・パッド内ビア検出といった外側の安全チェックを自動化する構成へ進める予定です。
-->

---

# おまけ (visualizer)

LLMが自動で配線しているとき、何が行われているかわからず、その後の変更の方針決めに著しく支障をきたしたため作成

<img src="assets/visualizer.png" style="max-height: 500px; object-fit: contain;" alt="visualizer">
