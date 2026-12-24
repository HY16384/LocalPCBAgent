---
marp: true
theme: default
lang: ja
size: 16:9
paginate: true
footer: "AIエージェントによるPCBレイアウト設計"
style: |
  /* 赤と青は基板の配線層（表・裏）専用。強調は基板の緑 --accent だけ、金 --gold はビアとパッドだけに使う */
  /* 2枚目の回路図は、層の色と混同しないよう 電源=紫・信号=緑・GND=黒 */
  section {
    --ink: #15191a;
    --ink-2: #4b5354;
    --ink-3: #667071;
    --line: #d9dfdd;
    --raised: #eff3f1;
    --page: #ffffff;
    --accent: #0a6b4b;
    --gold: #c8991a;
    --gold-ink: #7a5c08;
    --layer-f: #c83434;
    --layer-b: #3f6fb3;
    font-family: "Hiragino Sans", "Noto Sans JP", "Noto Sans CJK JP", "Yu Gothic", sans-serif;
    font-variant-numeric: tabular-nums;
    line-break: strict;
    word-break: auto-phrase;
    background: var(--page);
    color: var(--ink);
    font-size: 18px;
    line-height: 1.6;
    padding: 40px 64px 56px;
    display: flex;
    flex-direction: column;
    justify-content: flex-start;
  }
  h1 {
    position: relative;
    font-size: 30px;
    font-weight: 600;
    line-height: 1.4;
    color: var(--ink);
    border-bottom: 1px solid var(--line);
    padding-bottom: 12px;
    margin: 0 0 24px;
  }
  /* 目印: 見出しの線の始点に置くビア */
  h1::before {
    content: "";
    position: absolute;
    left: 0;
    bottom: -8px;
    width: 8px;
    height: 8px;
    border: 4px solid var(--gold);
    border-radius: 50%;
    background: var(--page);
    box-sizing: content-box;
  }
  h2 {
    font-size: 18px;
    font-weight: 600;
    line-height: 1.6;
    color: var(--ink);
    margin: 0 0 8px;
  }
  p { margin: 0 0 16px; text-wrap: pretty; }
  li, td, .cap, .rule { text-wrap: pretty; }
  ul { margin: 0; padding-left: 20px; }
  li { margin: 0 0 8px; }
  li + li { margin-top: 0; }
  ul.tight li { margin-bottom: 0; }
  strong { font-weight: 600; }
  a { color: var(--accent); text-decoration: underline; }
  code {
    font-family: "SF Mono", Menlo, Consolas, monospace;
    font-size: 0.9em;
    background: var(--raised);
    color: var(--ink);
    padding: 0 4px;
    border-radius: 4px;
    white-space: nowrap;
  }
  footer, section::after {
    font-size: 14px;
    color: var(--ink-3);
    bottom: 16px;
  }
  footer { left: 64px; }
  section::after { right: 64px; }

  /* 表 */
  table {
    display: table;
    width: 100%;
    border-collapse: collapse;
    font-size: 16px;
    line-height: 1.6;
    margin: 0;
  }
  table tr, table tr:nth-child(2n) { background: transparent; border: 0; }
  th, td {
    border: 0 !important;
    border-bottom: 1px solid var(--line) !important;
    padding: 8px 16px 8px 0 !important;
    text-align: left;
    vertical-align: top;
    color: var(--ink);
    background: transparent;
  }
  th { font-weight: 600; border-bottom-color: var(--ink) !important; }

  /* 段組 */
  .cols { display: grid; grid-template-columns: 1fr 1fr; gap: 48px; }
  .cols.three { grid-template-columns: 1fr 1fr 1fr; gap: 32px; }
  .rule { border-top: 1px solid var(--line); padding-top: 16px; }
  .cap { font-size: 16px; line-height: 1.6; color: var(--ink-2); }
  .note { font-size: 14px; color: var(--ink-3); }
  .lead { font-size: 22px; line-height: 1.6; }
  .key { color: var(--accent); font-weight: 600; }

  /* 1 表紙 */
  section.cover { justify-content: center; }
  section.cover h1 {
    font-size: 44px;
    line-height: 1.35;
    padding-bottom: 24px;
    margin-bottom: 32px;
  }
  section.cover .lead { margin-bottom: 40px; }
  section.cover .meta { color: var(--ink-2); margin: 0; }

  /* 2 基本 */
  .basics { display: flex; justify-content: space-between; align-items: center; margin-bottom: 24px; }
  .art-title { font-weight: 600; margin-bottom: 4px; }
  .art { position: relative; zoom: 1.15; }
  .art img { display: block; width: 100%; height: 100%; }
  .art span {
    position: absolute;
    transform: translate(-50%, -50%);
    white-space: nowrap;
    font-size: 14px;
    font-weight: 600;
    line-height: 1.2;
  }
  .art span.l { transform: translate(0, -50%); }
  .step { text-align: center; font-size: 16px; font-weight: 600; line-height: 1.4; }
  .step b { display: block; font-size: 30px; font-weight: 400; color: var(--ink-2); line-height: 1; }

  /* 3 KiCad */
  .kicad { display: grid; grid-template-columns: 672px 1fr; gap: 24px; }
  .kicad .view { height: 456px; border-radius: 8px; overflow: hidden; background: #f5f4ef; margin-bottom: 8px; }
  .kicad .view.board { background: #0f111a; }
  .kicad img { display: block; width: 100%; height: 100%; object-fit: contain; }

  /* 4 配置と配線のサイクル */
  .cycle { margin: 8px 0 12px; }
  .cycle .flow { grid-template-columns: 1fr 24px 1fr 24px 1.2fr 24px 1fr; margin-bottom: 0; }
  .cycle .back {
    position: relative;
    height: 16px;
    margin: 0 38% 16px 11%;
    border: 1px solid var(--ink-3);
    border-top: 0;
    text-align: center;
  }
  .cycle .back::before { content: "▲"; position: absolute; left: -6px; top: -4px; font-size: 14px; line-height: 1; color: var(--ink-3); transform: scale(0.7); }
  .cycle .back span { position: relative; top: 4px; padding: 0 12px; font-size: 14px; background: var(--page); color: var(--ink); }

  /* 5 ファイルと基板の見比べ */
  .versus { display: grid; grid-template-columns: 1fr 480px; gap: 32px; margin-bottom: 16px; }
  .versus pre { margin: 0 0 4px; padding: 12px 16px; height: 280px; box-sizing: border-box; background: var(--raised); border: 0; border-radius: 8px; overflow: hidden; }
  .versus pre code { font-size: 14px; line-height: 1.6; padding: 0; background: none; white-space: pre; color: var(--ink); }
  .versus mark { background: #f3dc97; color: var(--ink); padding: 0 2px; border-radius: 2px; }
  /* 1mm = 24px。基板画像の左上から (16, 34.2)mm の位置を切り出す */
  .versus .crop { position: relative; height: 280px; margin-bottom: 4px; border-radius: 8px; overflow: hidden; background: #0f111a; }
  .versus .crop img { position: absolute; width: 1248px; max-width: none; left: -384px; top: -821px; }
  .versus .ring { position: absolute; left: 207px; top: 137px; width: 24px; height: 24px; border: 2px solid #f3dc97; border-radius: 50%; box-sizing: border-box; }
  .versus .tag { position: absolute; left: 124px; top: 168px; font-size: 14px; line-height: 24px; color: #f3dc97; background: #0f111a; padding: 0 4px; }

  /* 7 流れ（4枚目でも使用） */
  .flow { display: grid; grid-template-columns: 1fr 24px 1.4fr 24px 1fr 24px 1fr; align-items: stretch; margin-bottom: 20px; }
  .flow.short { grid-template-columns: 1fr 24px 1.4fr 24px calc((100% - 72px) / 4.4 * 2 + 24px); }
  .flow > div { border: 1px solid var(--line); border-radius: 8px; padding: 8px 12px; background: #fff; }
  .flow > i { font-style: normal; align-self: center; text-align: center; color: var(--ink-3); }
  .flow b { display: block; font-weight: 600; }
  .flow small { display: block; font-size: 14px; line-height: 1.5; color: var(--ink-2); }
  .flow > .end { border-color: var(--accent); }
  .flow > .end b { color: var(--accent); }
  .flow > .fail { background: var(--raised); border-style: dashed; border-color: #9aa5a2; }

  /* 8 数字つきの所見 */
  .find { display: grid; grid-template-columns: 112px 1fr; column-gap: 16px; }
  .find > * { border-top: 1px solid var(--line); padding: 12px 0; }
  .find .n { font-size: 20px; line-height: 1.6; white-space: nowrap; }
  .find .n small { font-size: 18px; color: var(--ink-3); }
  .rows > p { border-top: 1px solid var(--line); padding: 12px 0; margin: 0; }

  /* 11 所要時間 */
  .result { display: grid; grid-template-columns: 416px 1fr; gap: 56px; margin-bottom: 16px; }
  .bars { display: grid; gap: 12px; }
  .bars .v { font-size: 30px; line-height: 1.2; }
  .bars .v.key { font-size: 44px; }
  .bars .v small { font-size: 18px; }
  .bars .b { height: 12px; background: #b3bdba; margin-top: 4px; }
  .bars .b.key { background: var(--accent); }

  /* 12 実例 */
  .strip, .strip-cap { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 24px; margin: 0 0 12px; }
  .strip img { display: block; width: 100%; height: 324px; object-fit: cover; object-position: 20% 50%; border-radius: 8px; }
  .strip-cap > div { font-size: 16px; line-height: 1.5; }
  .strip-cap b { font-weight: 600; font-size: 18px; }

  /* 13 引用 */
  blockquote {
    border: 0;
    margin: 16px 0 32px;
    padding: 0 32px;
    font-size: 22px;
    line-height: 1.6;
    color: var(--ink-2);
  }
  blockquote p { margin: 0 0 16px; }

  /* 16 visualizer */
  .viewer { display: grid; grid-template-columns: 240px 1fr; gap: 24px; }
  .viewer img { display: block; width: 100%; margin-top: -20px; }
---

<!-- _class: cover -->
<!-- _paginate: false -->
<!-- _footer: "" -->

# AIエージェントによる<br>PCBレイアウト設計

<p><span class="lead key">LLMを使って効率的かつ高品質な配置配線を実現できるか？</span><br>Local LLM・ツール・モデルの組み合わせの比較から見えたこと</p>

<p class="meta">03260458 / 山田智貴</p>

<!--
本日は、AIエージェントを使ってプリント基板（PCB）の自動レイアウトを検証したプロジェクトについて発表します。
最初にPCB設計の基本と実際のKiCadの画面を簡単に確認したあと、当初立てた「LLMを専用ツールで制約する」設計方針、ローカルLLMで直面した壁、そして最後に行った「ツール制約システム vs モデル単体 vs 探索エンジン単体」の直接対決から得られた意外な結論をお話しします。
-->

---

# 基板(PCB)設計の基本

<div class="basics">
  <div>
    <div class="art-title">① 回路図</div>
    <div class="art" style="width: 440px; height: 210px;">
      <img src="assets/pcb_schematic_art.svg" alt="回路図のイラスト">
      <span style="left: 83px; top: 103px;">IC (U1)</span>
      <span style="left: 192px; top: 56px; color: #7a3fa0;">電源 (+3.3V)</span>
      <span style="left: 188px; top: 118px; color: #0a6b4b;">信号線</span>
      <span style="left: 274px; top: 101px;">C1</span>
      <span style="left: 242px; top: 196px;">GND</span>
      <span style="left: 330px; top: 134px;">R1</span>
    </div>
  </div>
  <div class="step">配置・配線<b>→</b></div>
  <div>
    <div class="art-title">② 多層基板の断面</div>
    <div class="art" style="width: 490px; height: 210px;">
      <img src="assets/pcb_section_art.svg" alt="多層基板の断面イラスト">
      <span style="left: 111px; top: 46px; color: #fff;">IC (U1)</span>
      <span style="left: 220px; top: 55px; color: #fff;">C1</span>
      <span class="l" style="left: 30px; top: 90px; color: #fff;">表層 (F.Cu)</span>
      <span class="l" style="left: 30px; top: 136px;">内層 (GND等)</span>
      <span class="l" style="left: 30px; top: 182px; color: #fff;">裏層 (B.Cu)</span>
      <span class="l" style="left: 368px; top: 44px; color: var(--gold-ink);">ビア (Via)<br>層をつなぐ穴</span>
    </div>
  </div>
</div>

<div class="cols three">
  <div class="rule">
    <h2>① 回路図 vs. ボード図</h2>
    回路図は設計図、ボード図は実際の物理的な配置を決定する
  </div>
  <div class="rule">
    <h2>② 多層構造とビア</h2>
    同じ層で線は交差できない → 多層構造を持つ基板を使い、各層を接続するビアで上下接続（少ないほど良い）
  </div>
  <div class="rule">
    <h2>注意点: ただ繋げればいいわけではない</h2>
    <ul>
      <li>製造するために満たさなくてはいけないルールがある（配線間の距離など）</li>
      <li>電気的特性・熱特性も考慮する必要がある</li>
      <li>（見た目の良さも割と大事）</li>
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

<div class="kicad">
  <div>
    <div class="view"><img src="assets/kicad_rp2350_sch.svg" alt="KiCad 回路図の例（RP2350_80QFN_minimal）"></div>
    <h2>① 回路図（Schematic）</h2>
    <div class="cap">部品同士の電気的な接続関係を記述（対象：<code>RP2350_80QFN_minimal</code>）</div>
  </div>
  <div>
    <div class="view board"><img src="assets/kicad_rp2350_pcb.svg" alt="KiCad ボード図の例（RP2350_80QFN_minimal）"></div>
    <h2>② ボード図（PCB Layout）</h2>
    <div class="cap"><strong style="color: var(--layer-f);">赤</strong>＝表層配線 ／ <strong style="color: var(--layer-b);">青</strong>＝裏層配線 ／ 丸＝ビア</div>
  </div>
</div>

<!--
こちらが、今回の検証でも使用しているオープンソースCADソフト「KiCad」上の実際のデータ例です（Raspberry Pi RP2350 の最小構成基板）。
左側が回路図で、中央のマイコンや周囲のコンデンサ・フラッシュメモリ・ピンヘッダがどのピン同士でつながるかが書かれています。
右側がそれを実際の基板に落とし込んだボード図です。赤い線が表層の銅配線、青い線が裏層の銅配線で、交差を避けるためにビアを使って表と裏を行き来しています。中央のICのすぐ周りに小さなコンデンサが密集して並んでいる点も実際の基板設計の特徴です。
-->

---

# 配置と配線は切り離せない

<img src="assets/place_route_cycle.svg" alt="U1とJ1の3本の配線。J1の端子の並びが逆だと配線が交差し、J1を180度回転すると3本とも同じ層で通る" style="display: block; width: 100%; margin-bottom: 12px;">

<div class="strip-cap">
  <div><b>① 配置する</b><br>U1とJ1の位置と向きを決める</div>
  <div><b>② Aから配線</b><br>同じ層ではBとCをまっすぐ通せなくなることがわかる。回避するためにビアを追加したり、遠回りさせることもできるが、基本悪手
  </div>
  <div><b>③ 配置を修正</b><br>J1を180°回転すると端子の並びがそろい、3本とも同じ層で配線できるので、今回はこうするべきである</div>
</div>

## 流れ
<div class="cycle">
  <div class="flow">
    <div><b>配置</b><small>部品の位置と向きを決める</small></div><i>→</i>
    <div><b>配線</b><small>端子同士をつなぐ</small></div><i>→</i>
    <div><b>確認</b><small>未配線・ルール違反・ビア数・配線長</small></div><i>→</i>
    <div class="end"><b>完了</b></div>
  </div>
  <div class="back"><span>問題があれば、配置し直し</span></div>
</div>

<p class="lead key" style="margin: 0;">→ 部品を1つ動かすと、そこにつながる配線も引き直しになるため、配置と配線を何度も繰り返す必要がある</p>

<!--
ここで、なぜ配置と配線を何度も繰り返す必要があるのかを、3本の線だけの例で説明します。
左が最初の配置です。ICのU1とコネクタのJ1で、同じ記号の端子どうしをつなぎます。このとき、J1の端子の並びはU1と上下が逆になっています。
中央が、この配置のまま配線した状態です。先にAを引くと、BとCはAと交差するため、同じ層ではまっすぐ通せません。ビアで別の層に移すか遠回りさせることになり、その場所もなければ未配線として残ります。
右のように、J1を180度回転すると端子の並びがそろい、3本とも同じ層でつながります。変えたのは配線の引き方ではなく、部品の向きです。
実際の基板では部品も配線もずっと多く、部品を1つ動かすとそこにつながる配線も引き直しになります。そのため、配置、配線、確認を行い、問題があれば配置に戻る、という作業を何度も繰り返します。
-->

---

# PCB設計タスクの特徴

<div class="versus">
  <div>
    <h2>KiCadのボード図の中身</h2>
    <pre><code>(footprint "Capacitor_SMD:C_0402_1005Metric"
  (at <mark>98.625 110.42 180</mark>)
  (property "Reference" "C3" ...)
  (pad "1" smd roundrect
    (at <mark>-0.48 0</mark> 180) (size 0.56 0.62)
    (net "/XIN")))
...
(segment (start 99.6 107.5) (end 99.6 109.925)
  (width 0.15) (layer "F.Cu") (net "/XIN"))
(segment (start 99.6 109.925) (end <mark>99.105 110.42</mark>)
  (width 0.15) (layer "F.Cu") (net "/XIN"))</code></pre>
    <div class="note">3枚目の基板のファイル（約23,000行）から抜粋、一部省略</div>
  </div>
  <div>
    <h2>同じ場所の基板</h2>
    <div class="crop"><img src="assets/kicad_rp2350_pcb.svg" alt="コンデンサC3と水晶Y1の周辺の配線"><span class="ring"></span><span class="tag">C3の1番端子</span></div>
  </div>
</div>

<div class="cols three">
  <div class="rule">
    <h2>位置関係が直接書かれていない</h2>
    端子の位置は、部品の座標・向き・端子の相対位置などから計算して初めて分かる<br>
    部品の距離や、配線を通せる隙間などの計算はさらに難しい
  </div>
  <div class="rule">
    <h2>組み合わせが多い</h2>
    大量の素子について、置き方が最低4通りあり、これに部品の位置と、配線の経路が加わるので、組み合わせがとても多い
  </div>
  <div class="rule">
    <h2>様々な条件がコンフリクトする</h2>
    例えば、コンデンサはICの電源端子の近くに置きたい vs 他の端子から出る配線がたくさん通る場所なので置きたくない
  </div>
</div>

<!--
次に、この作業がなぜLLMにとって難しいのかを説明します。
左は、先ほどのRP2350基板のKiCadファイルから、コンデンサC3とその配線の部分を抜き出したものです。右が同じ場所の基板です。
右の画像では、C3の端子に線がつながっていることが見て分かります。しかし左のファイルにあるのは座標だけです。C3の1番端子の位置は、部品の座標が98.625と110.42、向きが180度、端子の相対位置がマイナス0.48なので、計算すると99.105と110.42になります。これが下の配線の終点と一致して、初めてつながっていると分かります。部品の重なりや、配線を通せる隙間があるかどうかも、同じように計算が必要です。
さらに、選択肢の数も膨大です。このあと実例で出てくる16部品の回路では、部品の向きだけで約43億通りあり、実際には位置と配線の経路も決めなければなりません。
また、コンデンサをICの近くに置くことと、他の配線の通り道を空けておくことのように、両立しにくい条件もあります。
-->

---

# 例

<div style="display: flex; justify-content: center; gap: 24px;">
  <img src="assets/layout_example.png" alt="部品が密集した箇所の配置と配線の例" style="height: 520px; border-radius: 8px;">
  <img src="assets/layout_example_kicad.png" alt="KiCadで表示した、ICの端子まわりの配置と配線の例" style="height: 520px; border-radius: 8px;">
</div>

---

# 今回の実験の設計思想

<!-- フロー図もHTMLで直接記述しているため、このファイルのテキストを書き換えるだけで編集できます -->

## 既存手法の例: LLMにCADファイルを直接編集させる

<div class="flow short">
  <div><b>LLM</b></div><i>→</i>
  <div><b>KiCadファイルを直接編集</b><small>数万行のテキストから座標や配線を直接出力</small></div><i>→</i>
  <div class="fail"><b>部品の重なり・ショート・未配線が起きやすい</b><small>製造ルールをテキスト指示だけで守りきれない</small></div>
</div>

## 今回の構成: LLMが検証付きツールを呼び出す

<div class="flow">
  <div><b>LLM (VLM)</b><small>配置や配線の方針を指示</small></div><i>→</i>
  <div><b>配置・自動配線ツール</b><small>部品配置ツール / 自動配線ツール (KRT)</small></div><i>→</i>
  <div><b>自動チェック</b><small>KiCad DRC ＋ 物理制約の検証</small></div><i>→</i>
  <div class="end"><b>問題なければ採用</b><small>違反・悪化時はロールバック</small></div>
</div>

<div class="cols" style="margin-top: 8px;">
  <div class="rule">
    <h2>既存手法のよくある(あった)問題点</h2>
    <ul>
      <li><strong>CADデータの直接の読み書きが下手:</strong> 数万行のKiCadファイルを直接編集させることになり、うまくいかないことが多い</li>
      <li><strong>物理的な制約の考慮不足:</strong> テキスト指示だけで製造ルールを守ったり、配線を綺麗にしたりするのが難しい</li>
      <li><strong>自動配線頼みの限界:</strong> 部品配置が悪いと、遠回りな配線・無駄なビア・未配線が残る</li>
    </ul>
  </div>
  <div class="rule">
    <h2>今回の実験: LLMとスクリプトを上手く組み合わせる</h2>
    <ul>
      <li><strong>LLMに生データを触らせない</strong></li>
      <li>スクリプトベースのツールを用意し、LLMがそれらを呼び出す（KiCadが提供するDRC ＋ Rust製A*自動配線ツール KiCadRoutingTools ＋ 自作の制約検証システム(Python)）</li>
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

# 壁①: ローカルLLMの性能限界

<p><strong>当初の仮説:</strong> 部品配置 ⇄ 配線は何度もループを回す必要がある → Localの小型VLM（<code>gemma4:12b-it-qat</code>、<code>bonsai-2:27b</code>など）を使えばコスト削減できるのでは？</p>

<p class="lead"><strong>→ 厳しいことが分かった</strong></p>

<div class="cols">
  <div>
    <h2>① 画像から位置関係を正しく読めない</h2>
    <p class="cap" style="margin-bottom: 12px;">見やすい専用画像を使い、単発の視覚テストを実施</p>
    <div class="find">
      <div class="n">14 / 15問</div>
      <div><code>gemma4:12b</code> : 「部品を置ける空きスペースの方向」を聞く質問で「なし」と誤答</div>
      <div class="n">17 / 20問</div>
      <div><code>gemma4:12b</code> : 2つの配置案からより良い方を選ぶ質問に、まともに答えられなかった（選択肢を入れ替えても2個目を選択していた）</div>
      <div class="n">2 / 15問</div>
      <div>よりサイズの大きい <code>bonsai-2:27b</code> で、上の空きスペース判定の問題への正答数</div>
    </div>
  </div>
  <div>
    <h2>② 実タスクで単純なプログラムに勝てない</h2>
    <p class="cap" style="margin-bottom: 12px;">未知基板5課題で <code>gemma4:12b</code> の成績を比較</p>
    <div class="rows">
      <p>部品を単純に近づけるスクリプトやランダム探索に<strong>1度も勝てなかった</strong></p>
      <p>履歴に画像が溜まると応答が遅くなる問題があった。会話の履歴をリセットすることで回避し、画像のレンダリングも改善させたが、追加の検証でもスクリプトの性能を上回れなかった</p>
      <p>位置関係を把握できないまま、同じ失敗や細かい移動を繰り返し、実用的な配置改善に至らなかった</p>
    </div>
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

# 壁②: Frontierモデルとツールの組み合わせでの性能限界

ローカルVLMが難しかったため、**Frontierモデル**（Claude Opus 5.6を使用）を使う方針に切り替え、未知の基板6課題で2つの方法を比較した

<style scoped>td { padding-top: 4px !important; padding-bottom: 4px !important; }</style>

<table>
  <thead>
    <tr>
      <th style="width: 112px;"></th>
      <th style="width: 480px;">方法A: モデルがルールを書き、探索プログラムが配置・配線</th>
      <th>方法B: モデルが専用ツールで直接配置＋スクリプトで配線仕上げ</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td><strong>手法</strong></td>
      <td>Frontierモデルに物理的制約や禁止エリアなどを書かせ、それを元に焼きなまし法を用いた探索プログラムで配置・配線</td>
      <td>複数の部品をまとめて動かせる配置ツールを用意し、モデル自身が基板画像を見ながら直接配置し、その後は部品を動かさず、ローカルのスクリプトを使って配線長やビア数が減るように処理</td>
    </tr>
    <tr>
      <td><strong>勝敗</strong></td>
      <td>1勝5敗</td>
      <td><span class="key">5勝1敗</span></td>
    </tr>
    <tr>
      <td><strong>品質</strong></td>
      <td>「このコンデンサをピンのすぐ横に置く」といった配置の意図がルール越しでは伝わらず、意図通りのレイアウトにならなかった</td>
      <td>高密度な基板でも性能は落ちなかった</td>
    </tr>
    <tr>
      <td><strong>時間</strong></td>
      <td>45分（改善が見られなくなったら切り上げる設定だったが、早く切り上げた場面はなかった）</td>
      <td>2〜12分で終了した</td>
    </tr>
    <tr>
      <td><strong>コスト</strong></td>
      <td>$0.12〜$0.61程度</td>
      <td>約$0.33〜$0.77</td>
    </tr>
  </tbody>
</table>

<div style="margin-top: 16px;">
  <h2 style="margin-bottom: 0;">この結果から生まれた仮説</h2>
  <p style="margin-bottom: 4px;">ルールに任せるより、Frontierモデル自身に直接操作させた方が品質も速度も大きく向上した</p>
  <p class="lead key" style="margin: 0;">→ 専用ツールを使わせるよりも、モデル単体にファイル編集含め全て任せた方が良いのか…？</p>
</div>

<!--
ローカルの小型VLMが難しかったため、次にFrontierモデルであるClaudeを使う方針に切り替え、2つの使い方を比較しました。
方法Aは、Claudeに制約ルールや配置禁止エリアだけを書かせ、実際の配置と配線はローカルの探索プログラムに45分かけて任せる方法です。しかし、ルール越しでは「どの部品をどのピンの横に置きたいか」という意図がうまく伝わらず、望ましい配置になりませんでした。
一方の方法Bは、複数の部品をまとめて動かせる専用ツールを用意し、Claude自身が画像を見ながら直接配置して、最後の配線の仕上げだけをローカルのスクリプトで行う方法です。こちらは6課題中5課題で方法Aを上回り、時間も2〜12分、コストも1ブロック1ドル未満に収まりました。
ここで大きな疑問が生まれました。モデルに直接操作させるほど結果が良くなるのであれば、「そもそも専用ツールで動きを縛らず、Frontierモデル単体にKiCadファイルを直接編集させた方がさらに良いのではないか？」という仮説です。
-->

---

# 参考: レイアウトの「良さ」をどう評価したか

<style scoped>
table { font-size: 18px; line-height: 1.8; }
th, td { padding: 16px 16px 16px 0 !important; }
</style>

| 評価の観点 | 確認する項目 | 評価方法 |
| --- | --- | --- |
| **1. 製造・動作の必須条件** | 全て配線済みであること<br>新たな製造ルール違反がないこと<br>指定した電気的制約の違反がないこと | Pythonスクリプトによる自動チェック |
| **2. 配線の効率とコスト** | 総配線長（mm）<br>ビアの数<br>実行時間とAPI利用料金 | プログラムによる自動計測 |
| **3. 見た目の質と実用性** | 部品の並びが整理されているか<br>コンデンサなど重要な部品がICの近くにあるか<br>配線に無駄な遠回りがないか | どちらの手法の結果かを隠して2つを見比べた |

<!--
ここで、レイアウトの「良さ」をどう評価しているかを説明します。私たちは3つの観点で評価を行っています。
1つ目は、製造・動作のための必須条件です。未配線が0本であること、新たなDRCエラーや電気的制約の違反が0件であることを、KiCadの公式DRCとPythonスクリプトで自動チェックします。
2つ目は、配線の効率とコストです。総配線長やビアの数、実行時間、API利用料金を自動で計測します。
3つ目は、見た目の質と実用性です。実はPhase 2の先行検証で、配線長やビア数から自動計算したスコアと、目視のブラインド評価が一致したのは16ペア中9回、56%しかありませんでした。配線を数ミリ短くするために、本来ICの近くに置くべきコンデンサを離してしまうケースがあるためです。
そこで、どちらの手法で作ったかを完全に隠して見比べるブラインド評価を併用しています。
-->

---

# 検証結果：モデル単体 vs ツール+モデル vs ツール単体

先の仮説を検証するため、専用ツールを与えずファイル直接編集＋`kicad-cli drc` のみで解かせる **モデル単体** を加え、未知の3基板・全5課題で3手法を比較した

<div class="result">
<div>

## 平均所要時間

<div class="bars">
  <div>モデル単体<div class="v key">9.2<small>分</small></div><div class="b key" style="width: 18.8%;"></div></div>
  <div>ツール+モデル<div class="v">43.4<small>分</small></div><div class="b" style="width: 88.6%;"></div></div>
  <div>ツール単体<div class="v">49.0<small>分</small></div><div class="b" style="width: 100%;"></div></div>
</div>

</div>
<div>

| 5課題の集計 | モデル単体 | ツール+モデル | ツール単体 |
| --- | --- | --- | --- |
| 目視評価での1位獲得 | **5 / 5** | 0 / 5 | 0 / 5 |
| 未配線ゼロの達成 | **5 / 5** | 4 / 5 | 3 / 5 |
| 追加のDRCエラー | 0件 | 0件 | 0件 |
| 配線幅ルール違反数 | **0 / 5** | 2 / 5 | 2 / 5 |
| 平均APIコスト | $1.92 | $1.90 | $0.00 |
| 平均配線長（※） | **150.7 mm** | 174.7 mm | 187.0 mm |

</div>
</div>

<div class="rule" style="padding-top: 12px;">
  <ul class="tight">
    <li>評価は全5課題で <strong>モデル単体 ＞ ツール+モデル ＞ ツール単体</strong> になった（ツール+モデルはツール単体に対して5/5勝）</li>
    <li>モデル単体は他二つよりも約5倍も高速だった</li>
    <li>APIのコストはモデル単体とツールの組み合わせであまり変わらなかった</li>
  </ul>
</div>

<!--
先ほどの仮説を確かめるため、専用ツールを一切与えず、隔離したフォルダ内でKiCadファイルを直接編集し、kicad-cliのDRCだけで確認する「モデル単体」を用意しました。これをツール制約システムと探索エンジン単体の3手法で、未知の3基板・全5課題を使って比較しました。
結果は予想を超えるもので、全5課題で「Bare Claude ＞ ツール制約システム ＞ エンジン単体」という一貫した順位になりました。
Bare Claudeは全5課題で未配線ゼロ・追加のDRCエラーゼロ・配線幅ルールもすべて遵守し、所要時間は平均9.2分とツール制約システムの約4.7倍高速でした。APIコストも約1.9ドルとほぼ変わらず、配線長も平均14%短くなっています。
-->

---

# 実際の例の比較：なぜ モデル単体 が上回ったのか

<div class="strip">
  <img src="assets/prot_s0_bare.png" alt="モデル単体によるprotector s0の配置">
  <img src="assets/prot_s0_system.png" alt="ツール+モデルによるprotector s0の配置">
  <img src="assets/prot_s0_engine.png" alt="ツール単体によるprotector s0の配置">
</div>

<div class="strip-cap">
  <div>
    <b class="key">1位 モデル単体</b><br>
    168.4 mm・7ビア・未配線0<br>
    9分 ／ $1.91<br>
    抵抗とコンデンサがICの横に2列で整列し、線がほとんど交差していない
  </div>
  <div>
    <b>2位 ツール+モデル</b><br>
    207.7 mm・10ビア・未配線0<br>
    44分 ／ $2.15<br>
    全体はまとまっているが、<code>R9</code> が上に離れているのと、配置がやや不揃い
  </div>
  <div>
    <b>3位 ツール単体</b><br>
    217.1 mm・6ビア・未配線0<br>
    49分 ／ $0<br>
    部品の向きや位置が散らばっていて、長い迂回が発生
  </div>
</div>

<div class="rule" style="padding-top: 12px;">
  <strong>モデル単体が上回った理由:</strong> 座標を目分量で手書きするのではなく、<span class="key">自ら小さなPythonスクリプトを書いて</span>パッド・配線の座標を正確に解析し、整列した配置とビアの少ない配線を計算して <code>kicad-cli drc</code> で高速に修正していた
</div>

<!--
実際の配置図で3手法を並べて比較します。4層基板 openair-max の保護回路ブロック（16部品・15ネット）の結果です。
左のBare Claudeは、中央のICの左側にコンデンサと抵抗が2列で綺麗に整列し、水色の接続線もほぼ交差していません。配線長は168.4mmで最も短く、所要時間も9分でした。
なぜ、当初「直接編集は失敗しやすい」と考えていたモデル単体がここまで良い結果を出したのでしょうか。
実行ログを見ると、Bare Claudeは生の座標を手書きしていたのではなく、自分で小さなPythonスクリプトを書いて周囲のパッドや配線の座標を正確に取得し、整列配置と直線配線を計算してkicad-cliのDRCで高速に検証・修正していました。良かれと思って作った専用ツールの方が、結果的にモデルの柔軟な進め方を縛っていたことが分かりました。
-->

---

# そういえば...

Anthropicから出ているドキュメント [Unhobbling agent harnesses](https://claude.dev/blog/unhobbling-agent-harnesses/) にて、ハーネスが逆にモデルの性能を落としうることが指摘されていた

> Agent harnesses need to balance adding structure with getting out of Claude’s way.
>
> Harness engineering often involves adding structure, such as prescriptive instructions, to patch model limitations or fix observed agent failures. But, as Claude gets more capable, it’s important to get out of Claude’s way by removing structure that is no longer helpful ... (略)

<p class="lead key">→ 今回自作したハーネスの自由度が少なく、かえってモデルの制約になっていた可能性がかなり高い</p>

---

# 考えられる改善点について

<div class="cols">
  <div>
    <h2 style="margin-bottom: 12px;">適用範囲について</h2>
    <div class="rows">
      <p>実験は基板の一区画に限定して行ったため、大規模かつ素子の配置密度が高い設計についても同様かは未検証</p>
      <p>特に高密度の基板に対しては配置の綺麗さ等の曖昧さが減って、アルゴリズムベースの手法の方が効率的にできる可能性が高いような気もする</p>
    </div>
  </div>
  <div>
    <h2 style="margin-bottom: 12px;">考えられる改善点</h2>
    <div class="rows">
      <p>モデルが生成するようなスクリプトに近い自由度を持ちつつ、さらに高速でtoken効率よく処理ができるようなハーネスにする</p>
      <p>ローカルLLMを学習させて、作業の一部を肩代わりできるようにする</p>
    </div>
  </div>
</div>

<!--
この結果にはいくつか注意点と限界もあります。
まず、protectorとnrf-coreの比較は過去の実験で見た基板の特徴が分かったため完全なブラインドではありませんでしたが、配線長が13〜20%短いなど数値面でも明確な差がありました。またドローン基板では、ツール側の領域設定バグで不利になった点と、Bare Claudeが製造費の上がるパッド内ビアを4箇所使っていた点があります。さらに16部品を超える規模や基板全体、高速差動ペアはまだ検証できておらず、モデル単体は基板ファイル全体を読むためプライバシー面の配慮も必要です。
これらを踏まえ、今後は専用ツールで操作を縛るのではなく、隔離環境内での直接編集を中核にしつつ、対象外の誤変更拒否やDRC・パッド内ビア検出といった外側の安全チェックを自動化する構成へ進める予定です。
-->

---

# まとめ

<p><strong>最初の問い:</strong> LLMを使って効率的かつ高品質な配置配線を実現できるか？</p>

<style scoped>
table { font-size: 18px; }
th, td { padding: 12px 16px 12px 0 !important; }
</style>

<table>
  <thead>
    <tr>
      <th style="width: 264px;">試した方法</th>
      <th style="width: 440px;">結果</th>
      <th>分かったこと</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td><strong>ローカルLLM＋ツール</strong></td>
      <td>スクリプトにも勝てなかった</td>
      <td>画像から必要な文脈を読み取れるほどの性能がなかった</td>
    </tr>
    <tr>
      <td><strong>Frontierモデル＋ツール</strong></td>
      <td>ルールを書かせるより、直接配置させた方が良かった</td>
      <td>配置の意図は、ルール越しでは伝わりにくいことが原因と考えられる</td>
    </tr>
    <tr>
      <td><strong class="key">Frontierモデル単体</strong></td>
      <td>すべての課題で目視での評価が1位・未配線もゼロだった<br>ツール+モデルより数倍速かった</td>
      <td>必要なスクリプトをモデル自身で書いて、柔軟に配置と配線を処理できることが必要だった？</td>
    </tr>
  </tbody>
</table>

<p class="lead key" style="margin: 24px 0;">→ 基板の一区画であれば、Frontierモデル単体に任せる方法が最も速く、品質も高かった</p>

<div class="rule">
  <strong>残った課題:</strong> 大規模・高密度な基板での検証と、モデルの自由度を保ったより速くtoken効率の良いハーネスの作成
</div>

<!--
最後にまとめです。最初の問いは、LLMを使って効率的かつ高品質な配置配線を実現できるか、でした。
まずローカルLLMにツールを使わせましたが、画像から位置関係を正しく読めず、部品を近づけるだけのスクリプトにも勝てませんでした。
次にFrontierモデルとツールを組み合わせました。ルールを書かせて探索プログラムに任せるより、モデルに直接配置させた方が良く、6課題で5勝1敗でした。
そこでツールを外してモデル単体に任せたところ、5課題すべてで目視評価1位、未配線ゼロとなり、時間も平均9.2分で、ツールと組み合わせた場合より約5倍速く終わりました。
したがって、基板の一区画であれば、今回比べた中ではFrontierモデル単体に任せる方法が最も速く、品質も高い、というのが今回の結論です。
ただし、大規模な基板や高密度な基板ではまだ確かめていません。今後はその検証と、モデルの自由度を保ったまま、より速く効率の良いハーネスを作ることが課題です。
-->

---

# おまけ (visualizer)

<div class="viewer">
  <div style="word-break: normal;">LLMが自動で配線しているとき、何が行われているかわからず、その後の変更の方針決めに著しく支障をきたしたため作成</div>
  <img src="assets/visualizer.png" alt="自動配線の各ステップと、開始時・最良時の基板を並べて表示するビューア">
</div>
