---
marp: true
theme: default
size: 16:9
paginate: true
footer: "LocalPCBAgent — ツール制約付きAIエージェントによるPCB自動レイアウトの検証（ドラフト）"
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
  .fig-box.lose {
    border-color: #dc2626;
    background: #fef2f2;
  }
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
---

<!-- _class: lead -->
<!-- _paginate: false -->
<!-- _footer: "" -->

# ツール制約付きAIエージェントによる<br>プリント基板（PCB）自動レイアウトの検証

<p class="subtitle">ローカルLLMの限界から導いた「視覚配置 × 決定論的配線」ハイブリッド構成</p>

<p class="meta">[氏名] ／ [所属] ／ [発表日]</p>

<div class="hook">
  「AIはショートを起こさずに、電子回路の“物理的な街づくり”を設計できるか？」
</div>

<!--
本日は、AIエージェントを使ってプリント基板（PCB）のレイアウトを自動設計するプロジェクトについて発表します。
皆さんの中には電子工作や基板設計に馴染みのない方も多いと思いますので、最初に1分半だけ「基板設計とは何か、なぜ難しいのか」を身近な例えでご説明し、その後でなぜ単純にLLMを使うと失敗するのか、そしてローカルLLMで実際にぶつかった壁と、それをどう乗り越えて現在の設計にたどり着いたかをお話しします。
-->

---

# プリント基板（PCB）設計とは？ — 「路線図」から「多層都市」へ

<div class="diagram-wrap">
  <img src="assets/pcb_basics.svg" style="max-height: 300px;" alt="回路図と多層PCBの断面イメージ">
</div>

<div class="grid-3">
  <div class="card">
    <div class="card-title">① 回路図 vs. レイアウト</div>
    回路図は地下鉄の<strong>路線図</strong>（接続のみ）。レイアウトは<strong>実寸の都市地図</strong>（ミリ単位配置・衝突ゼロ）。
  </div>
  <div class="card">
    <div class="card-title">② 多層構造とビア（Via）</div>
    同じ階で線は交差不可。2〜8層の銅フロアを<strong>小さなエレベーター穴（ビア）</strong>で上下接続（少ないほど良い）。
  </div>
  <div class="card">
    <div class="card-title">③ 点つなぎパズルではない</div>
    <strong>DRC</strong>（製造ルール）、電源ピン横（2〜3 mm）の<strong>コンデンサ</strong>配置、1 mm移動で周囲が連鎖的に詰まる幾何結合。
  </div>
</div>

<!--
まず90秒で、今日出てくるPCB用語を4つだけ押さえます。
1つ目、回路図とレイアウトの違いです。回路図は地下鉄の路線図のように「どの部品とどの部品がつながるか」だけを表します。一方、今回扱うレイアウト設計は、それを実際の都市地図に落とし込む作業で、ミリ単位で部品を並べ、銅の配線を引きます。
2つ目、ビアです。同じ階で線が交差するとショートしてしまうので、基板は2層から8層の立体構造になっており、階をまたぐための小さなエレベーター穴を「ビア」と呼びます。このビアは少ないほど良い設計です。
3つ目、なぜこれが単なるパズルではないか。工場で作るための絶対ルールであるDRC（製造ルールチェック）を守る必要があり、さらにデカップリングコンデンサと呼ばれる小さな部品は、電気の安定供給のためにチップの電源ピンのすぐ隣、2〜3ミリ以内に置かなければなりません。しかも部品を1ミリ動かすだけで周りの配線が全部詰まるため、非常に難しい空間最適化問題になります。
-->

---

# 既存の「LLM × PCB」の限界と本研究の設計原則

<div class="diagram-wrap">
  <img src="assets/workflow_comparison.svg" style="max-height: 240px;" alt="従来型LLMとニューロ・シンボリック設計の比較">
</div>

<div class="grid-2">
  <div class="card danger">
    <div class="card-title">既存アプローチの典型的な問題点</div>
    <ul class="small-list">
      <li><strong>座標・S式の直出力が破綻:</strong> 数万行のKiCadファイルを直接編集させると幻覚・重なり・ショートが多発</li>
      <li><strong>物理・製造ルールの忘却:</strong> テキスト指示だけでは配線幅やコンデンサ近接配置を守れない</li>
      <li><strong>自動配線器頼みの限界:</strong> 部品配置が悪いと遠回り・ビア過多・未配線（断線）が残存</li>
    </ul>
  </div>
  <div class="card primary">
    <div class="card-title">本研究：ニューロ・シンボリック設計</div>
    <ul class="small-list">
      <li><strong>LLMに生の銅配線・座標計算を触らせない</strong></li>
      <li>決定論的ツール（<strong>KiCad公式DRC</strong> ＋ <strong>Rust製A*ルータ KRT</strong> ＋ <strong>Python制約検証</strong>）を高水準ツール化</li>
      <li><strong>トランザクション方式:</strong> 1手ごとに自動検証し、ルール違反・悪化は必ずロールバック</li>
    </ul>
  </div>
</div>

<!--
では、今のLLMをそのままPCB設計に使うとどうなるでしょうか。
KiCadという設計ソフトのファイルは数万行のテキストですが、LLMに座標を直接書かせると、部品同士が重なったり配線がショートしたりします。逆に、既存の自動配線ソフトに丸投げしても、部品の置き方が悪いと遠回りだらけになり、線がつながらない「未配線」が残ります。
そこで本研究では、「LLMには生の銅配線を一切触らせない」という設計原則を採りました。LLMは「この部品群をチップの横にまとめて置く」といった高水準の指示だけを出し、実際の配置判定・配線・公式DRCによる製造チェックはすべて決定論的なプログラムが担当します。ルール違反や悪化が起きれば自動で元の状態に巻き戻すため、絶対に壊れた基板を出力しない仕組みです。
-->

---

# 壁① — ローカルLLMで直面した3つの限界

**当初仮説:** コスト削減のため、手元（Ollama / Apple Silicon 18 GB）の小型VLM（`gemma4:12b-it-qat`, `bonsai-2:27b`）を設計ループの中核に据える → **厳密な切り分け検証で3つの壁が判明**

<div class="grid-3" style="margin-top: 14px;">
  <div class="card danger">
    <div class="card-title">① 視覚・空間認識の崩壊</div>
    <div class="stat">14/15 "none"<br>17/20 常に"B"</div>
    <ul class="small-list">
      <li>単独プローブ（<code>m2_vision.py</code>）で専用画像を評価</li>
      <li><code>gemma4:12b</code>（~263視覚トークン）は空き方向で崩壊、A/B入替でも同一回答</li>
      <li>27Bの <code>bonsai-2:27b</code> でも空き方向 <strong>2/15</strong>・交差 <strong>8/15</strong></li>
    </ul>
  </div>
  <div class="card danger">
    <div class="card-title">② コンテキスト遅延の壁</div>
    <div class="stat">10s → 64s<br>（約5倍に急増）</div>
    <ul class="small-list">
      <li>画像5〜6枚（約8kトークン）で1ターン <strong>10〜13秒 → 53〜64秒</strong>へ急悪化</li>
      <li>思考モード（Thinking）有効時は2,048トークンで <strong>2分超タイムアウト</strong></li>
      <li>限られた制限時間で十分な探索手数を確保できない</li>
    </ul>
  </div>
  <div class="card danger">
    <div class="card-title">③ 未知基板での敗北</div>
    <div class="stat">0勝 5敗<br>（単独勝利ゼロ）</div>
    <ul class="small-list">
      <li>Held-out 5タスクで <code>Gemma+配線仕上げ</code> を比較</li>
      <li>単純な決定論的ベースライン（<code>Mover</code> / <code>Random</code>）に1勝もできず</li>
      <li>同一失敗の反復や機械的な移動で時間切れ</li>
    </ul>
  </div>
</div>

<!--
ここからは、実際に実験してぶつかった大きな壁をお話しします。
当初はコストを抑えるため、手元のMacのOllama上で動くローカルの視覚言語モデル、gemma4:12b や bonsai-2:27b を使ってレイアウトを改善する計画でした。
しかし厳密に検証すると、3つの深刻な問題が判明しました。
1つ目は空間認識の崩壊です。見やすい専用画像を作って7種類の単独テストを行ったところ、gemma4:12b は空きスペースの判定で15問中14問を「なし」と答え、2枚の基板の比較では20問中17問で無条件に「B」を選びました。画像を左右入れ替えても同じ理由で「B」と答える状態です。
2つ目はローカル推論の遅延です。画像が5〜6枚溜まって8千トークンを超えると、1手の応答が10秒から一気に約1分へ跳ね上がり、思考モードでは2分以上固まってしまいました。
3つ目に、これらが響いて未知の5つの基板テストでは、ローカルLLMは単純なルールベースやランダム探索に1勝もできませんでした。
-->

---

# 壁② — 2度目の仮説棄却と最終アーキテクチャ

<div class="grid-3">
  <div class="card danger">
    <div class="card-title"><span class="badge ng">案1 棄却</span>ローカルVLM直接操作</div>
    小型VLMは空間位置を読めず、遅延も致命的。<br>→ 未知基板 <strong>0勝5敗</strong>
  </div>
  <div class="card danger">
    <div class="card-title"><span class="badge ng">案2 棄却</span>仕様書LLM＋SA配置</div>
    Phase 2検証：禁止領域経由では空間意図が伝わらず、コンデンサが遠離。<br>→ ブラインド <strong>1/6</strong>
  </div>
  <div class="card success">
    <div class="card-title"><span class="badge ok">案3 採用</span>VLM直接配置＋ローカル仕上げ</div>
    高水準ツール＋キャッシュで直接配置。<br>→ ブラインド <strong>5/6勝</strong>・<strong>2〜12分</strong>（約1/4時間）・<strong>$0.33〜$0.77</strong>
  </div>
</div>

<h2 style="margin-top: 22px;">最終アーキテクチャ：役割の明確な分担</h2>

<div class="grid-2" style="margin-top: 6px;">
  <div class="card primary">
    <div class="card-title">① フロンティアVLM（視覚・部品配置担当）</div>
    <ul class="small-list">
      <li>専用画像（配置図＋銅配線図）と高水準ツール（最大6部品同時配置 <code>place_group</code> 等）を使用</li>
      <li>回路の意図に沿った配置ドラフトを数分・約$1で作成</li>
    </ul>
  </div>
  <div class="card success">
    <div class="card-title">② ローカル決定論的エンジン（安全・配線仕上げ／トークン0）</div>
    <ul class="small-list">
      <li><strong>KiCad公式DRC</strong> による絶対的な製造ルール保証</li>
      <li>部品位置を動かさず、配線長・ビア数を詰める決定論的クリーンアップ（追加APIコスト0）</li>
    </ul>
  </div>
</div>

<!--
そこで次に、「ローカルの強い最適化エンジン（焼きなまし法）に配置と配線を任せ、賢いクラウドLLM（Claude）には最初にルール仕様書を書かせてレビューだけさせる」という第2の仮説を立て、未知の公開基板3種類・6ペアで厳密なブラインド比較を行いました。
すると、この仮説もデータによって綺麗に覆されました。
ルール越しに間接的に指示しても「このコンデンサをこのピンの真横に置きたい」という空間の美意識がうまく伝わらず、45分回した最適化エンジンよりも、私たちが作った高水準ツールを使ってフロンティアLLM自身が直接配置した基板の方が、ブラインド評価で6戦5勝してしまったのです。しかもプロンプトキャッシュのおかげで、時間は2〜12分、コストは1ブロックわずか50〜100円程度でした。
この結果から、「空間のセンスと配置はフロンティアVLM、製造ルール検証と配線仕上げはトークン消費ゼロのローカルエンジン」という最終構成にたどり着きました。
-->

---

# 非専門家にもわかる「設計の良さ」の3段階評価軸

| 段階 | 評価項目 | ソフトウェア開発での例え | 測定方法 |
|---|---|---|---|
| **Tier 1**<br>必須の正しさ | **未配線数 ＝ 0**<br>**新規DRCエラー ＝ 0**<br>**電気ルール違反 ＝ 0** | コンパイルが通り、<br>単体テストが全件Passする | KiCad公式DRC ＋ Python検証<br>（完全自動） |
| **Tier 2**<br>定量効率 | **総配線長（mm）**<br>**ビア数（階層移動回数）**<br>**実行時間・APIコスト** | 実行速度・メモリ消費量 | 自動計測<br>（完全自動） |
| **Tier 3**<br>設計品質 | **配置の整然さ・対称性**<br>**コンデンサの近接配置**<br>**信号線の素直さ** | コードの可読性・<br>アーキテクチャの美しさ | **X / Y をランダム化・<br>スコア非公開でブラインド評価** |

<div class="callout">
  <strong>重要な研究上の気づき（なぜ Tier 3 が必須か）：</strong><br>
  Phase 2 において「数学的コスト（配線長＋ビア）」と「ブラインド視覚評価」が一致したのは <strong>16ペア中わずか9回（56%）</strong>。<br>
  数値が短いだけの最適化は、コンデンサを離すなど「物理的に悪い近道」を選びうる → <strong>自動チェック＋ブラインド評価の両輪</strong>が必須。
</div>

<!--
ここで大事な問いに移ります。「基板設計を知らない人が見て、結果が良いかどうかをどう判断すればいいのか？」という点です。
私たちは評価を、ソフトウェア開発と同じ3段階のステップに分けました。
まず第1段階は「コンパイルが通りテストに合格するか」に相当する、未配線ゼロ・新規DRCエラーゼロ・電気ルール違反ゼロです。これはKiCadが機械的に判定します。
第2段階は「実行速度」に相当する配線の短さ、ビアの少なさ、実行時間、APIコストです。
しかし実験で重要な発見がありました。Phase 2の検証で、数学的なコスト関数と人間による視覚評価が一致したのは16回中わずか9回、ほぼコイントスと同じだったのです。配線長を数ミリ縮めるために、大事なコンデンサをチップから遠ざけてしまうからです。
そこで第3段階として、どちらの手法が作ったかを完全に隠したブラインドA/B評価を組み合わせることで、客観性と設計品質の両方を検証しています。
-->

---

# 実験結果サマリー：先行検証（Phase 2〜3 Step 2）と最終比較枠

| 実験フェーズ | 対象基板（ペア数） | 未配線ゼロ | ブラインド勝率 | 所要時間（提案 vs 単独） | 平均コスト |
|---|---|---|---|---|---|
| **Phase 2**<br>（先行・標準基板） | `cold-uart`, `pic-boost`,<br>`mixer-ref`（6ペア） | **6 / 6**（提案）<br>6 / 6（単独） | **5 / 6 1位**<br>（仕上げ 3/3勝） | **2〜12分**<br>vs. 39〜47分 | **$0.54**<br>/ブロック |
| **Phase 3 Step 2**<br>（先行・高密度SMD） | `camera`, `tof`<br>（4ペア） | **4 / 4**（提案）<br>2 / 4（単独：1〜3本断線） | **4 / 4 全勝** | **8〜27分**<br>vs. 46分 | **$1.35**<br>/ブロック |
| **Phase 3 Step 4**<br>（最終・未知4/8層） | `openair-max` (`protector`)<br>`royalblue54L` (`nrf-core`)（4ペア） | **[追記予定]** | **[追記予定]** | **[追記予定]** | **[上限$13内]** |

<div class="callout todo">
  <strong>【最終性能比較 追記枠（現在実験中）】</strong><br>
  Step 2 の <code>camera</code> / <code>tof</code> はエンジン調整にも使用済み。現在、<strong>完全未知の高密度4層・8層基板（Step 4）</strong>での最終性能比較を実施中であり、結果確定後に上表および詳細比較グラフを差し替え予定。
</div>

<ul class="small-list" style="margin-top: 10px;">
  <li><strong>先行検証の傾向:</strong> 高密度基板で45分の決定論的エンジンが未配線を残した案件も、提案手法はすべて未配線0・新規エラー0で完走。ローカル配線仕上げは追加トークン <strong>0</strong> でコストをさらに <strong>2〜4%</strong> 改善。</li>
</ul>

<!--
先行検証の結果と、現在進行中の最終比較の枠組みがこちらです。
まず上段のPhase 2、未知の公開基板3種類では、提案手法が全6ケースで未配線ゼロを達成し、ブラインド評価で6戦5勝、時間は45分に対してわずか2〜12分、コストは1ブロック約54セントでした。
続いて中段のPhase 3 Step 2、部品が密集した難しい高密度表面実装基板（camera と tof）での4ペア比較です。45分間走らせたローカル最適化エンジンは、tof 基板の2回とも1〜3本の未配線を残して詰まってしまいましたが、提案手法は全4回とも未配線ゼロ・新規DRCエラーゼロで完走し、ブラインド評価も4戦全勝、コストは平均1.35ドルでした。
なお、肝心の最終性能比較として、チューニングに一切使っていない完全未知の4層・8層高密度基板での検証（Step 4）を現在進めており、結果が出次第こちらに実測値を反映します。
-->

---

# 実例比較（先行検証）：高密度 `tof` 基板 Seed 0

<div class="grid-2" style="margin-top: 2px;">
  <div class="fig-box win">
    <div class="card-title"><span class="badge ok">提案手法</span>VLM配置 ＋ ローカル配線仕上げ</div>
    <img src="assets/tof_s0_proposed.png" style="max-height: 335px; object-fit: contain;" alt="提案手法によるtof基板レイアウト">
    <div class="fig-cap">
      <strong>未配線 0本・新規エラー 0件</strong> ／ 約20分 ／ コスト <strong>$1.51</strong><br>
      中央のIC2個・抵抗群（R3–R6）が整列、<code>MISO_1V8</code> も結線済。
    </div>
  </div>
  <div class="fig-box lose">
    <div class="card-title"><span class="badge ng">比較対象</span>ローカル最適化エンジン単独（46分）</div>
    <img src="assets/tof_s0_engine.png" style="max-height: 335px; object-fit: contain;" alt="ローカル最適化エンジン単独によるtof基板レイアウト">
    <div class="fig-cap">
      <strong>未配線 3本残存</strong>（破線 <code>MISO_1V8</code> が断線） ／ 所要 46分<br>
      U1が90°回転し、電源線が外周を大きく迂回して配線余地を圧迫。
    </div>
  </div>
</div>

<div class="callout todo" style="margin-top: 10px; padding: 7px 14px; font-size: 14.5px;">
  <span class="badge wip">後日差し替え可</span> Step 4 完了後、完全未知基板（<code>openair-max</code> / <code>royalblue54L</code>）の最終比較画像へ差し替え予定（予備例：<code>camera</code> s1 は提案 173.5 mm・ビア7 vs 単独 213.6 mm・ビア14）。
</div>

<!--
先行検証の実際の基板画像で違いを見てみましょう。こちらは高密度の距離センサ（tof）基板の比較です。
右側が45分回した従来の決定論的エンジン、左側が私たちの提案手法です。
専門知識がなくても注目してほしい点が3つあります。
1つ目、右側の赤い枠を見てください。白い破線だけで銅の配線が通っていません。これが配線をつなぎきれなかった「未配線」で、右の基板は合計3本が断線したまま終わりました。一方、左の提案手法は白枠の銅配線で綺麗に結線されています。
2つ目、部品の並び方です。左側は中央の2つのチップが向きを揃えて並び、右側の小さな抵抗群も整然と縦に並んでいます。右側はチップが90度横倒しになり、電源線が外周を大きく遠回りしています。
3つ目、これだけの品質差がありながら、左側は半分以下の時間・約1.5ドルで仕上がっています。
-->

---

# 現状の限界と今後の課題

<div class="grid-2" style="margin-top: 10px;">
  <div class="card">
    <h2>現状の限界（スコープ整理）</h2>
    <ul class="small-list">
      <li><strong>部分ブロック単位の検証:</strong> 現在は1ブロック（5〜16部品）単位の評価であり、基板全体（100部品超）の自動ブロック分割は未実装</li>
      <li><strong>公開基板の学習データ混入リスク:</strong> KiCad公式デモ基板を使用しているため事前学習で見た可能性をゼロにはできない → Step 4では<strong>設計者配置との距離を定量計測</strong>し暗記の兆候をチェック</li>
      <li><strong>評価者数と対象機能:</strong> ブラインド評価は単一評価者・小サンプル。電源ベタ銅（Pour）の新規生成や両面自動配置は対象外</li>
    </ul>
  </div>
  <div class="card primary">
    <h2>今後のステップ</h2>
    <ul class="small-list">
      <li><strong>Phase 3 Step 4 の完了:</strong> 完全未知の高密度4層・8層基板での最終性能比較・暗記チェック</li>
      <li><strong>決定論的ビアスティッチング:</strong> トークン消費0の後処理としてグランド面の接続補強（<code>split_pour</code> / <code>starved_thermal</code> 対策）を追加</li>
      <li><strong>全体設計への拡張 & 次世代ローカルVLM:</strong> 複数ブロックの階層分割、高解像度視覚トークンを持つ小型VLM＋軌跡データでのファインチューニング</li>
    </ul>
  </div>
</div>

<!--
もちろん、まだ課題も残っています。
第1に、現在は5〜16部品ほどの「機能ブロック」単位の検証であり、100部品を超える基板全体を自動で分割して設計するところまでは到達していません。
第2に、公開されているKiCadのデモ基板を使っているため、クラウドLLMが事前学習で元の設計を知っていた可能性は完全には排除できません。そこで現在実行中のStep 4では、設計者の元配置との距離も数値化して、暗記に頼っていないかを確認しています。
今後は、このStep 4の最終比較を完了させた上で、グランド補強用のビアスティッチングをトークン消費ゼロの後処理として追加し、最終的には基板全体の自動設計へと拡張していく予定です。
-->

---

# まとめ — 本研究から得られた3つの知見

<div class="card primary" style="margin-bottom: 12px;">
  <div class="card-title">1. 【システム設計】「LLMの直感 × 決定論ツールの厳密さ」が最適解</div>
  生の幾何計算をLLMにやらせず、<strong>視覚的な配置判断はVLM、製造ルール保証と配線最適化は決定論的エンジン</strong>に分担することで、速く・安く・未配線ゼロを実現。
</div>

<div class="card" style="margin-bottom: 12px;">
  <div class="card-title">2. 【ローカルLLMの現実】小型VLMの壁は「知識」ではなく「空間視覚解像度と遅延」</div>
  現行12B〜27BのローカルVLMは専用画像でも空間位置を正しく読めず、コンテキスト増による遅延（10s→64s）も致命的。まずは切り分けプローブで知覚能力を測ることが重要。
</div>

<div class="card success" style="margin-bottom: 18px;">
  <div class="card-title">3. 【評価手法】「数値スコアが最良 ＝ 良い設計」ではない</div>
  配線長などの代理指標は人間の設計品質と <strong>56%（9/16）</strong>しか一致しなかった。ハードウェアAIの評価には、<strong>自動ルール検証（Tier 1）＋定量的効率（Tier 2）＋ブラインド視覚評価（Tier 3）</strong>の併用が不可欠。
</div>

<div style="text-align: center; font-size: 20px; font-weight: 700; color: #1e293b; margin-top: 8px;">
  ご清聴ありがとうございました。ご質問をお待ちしています。
</div>

<!--
最後に、本研究のまとめを3点お伝えします。
1点目、AIによるハードウェア設計では、LLMに生の座標や配線を任せきりにせず、空間のセンスはVLM、物理ルールと配線仕上げは決定論的ツールという分業が最も有効でした。
2点目、ローカルLLMの検証を通じて、現行12B〜27Bモデルのボトルネックは知識不足ではなく空間的な視覚認識とコンテキスト遅延にあることを定量的に確認しました。
3点目、配線長などの数値スコアは実際の設計品質と半分強しか一致しないため、自動チェックとブラインド評価を組み合わせた検証の重要性を示しました。
以上で発表を終わります。ご清聴ありがとうございました。
-->
