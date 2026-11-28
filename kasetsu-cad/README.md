# kasetsu-cad：仮設計画 自動作成エンジン（Archicad 28 / Copilot Studio 連携 PoC）

敷地と建物の寸法から、**足場・仮囲い・ゲート・タワークレーン・現場事務所**の仮設計画モデルを自動で作る。
出力は Archicad 28 で結合できる **IFC4**、概算数量 **CSV**、平面プレビュー **SVG**、自動チェック結果。

```
Teams（Copilot Studio）→ Power Automate → SharePoint inbox
   → 生成PC（本エンジン）→ outbox（IFC/CSV/SVG/report）→ Teams 通知 → Archicad 28 で結合・検討
```

## 考え方

- **LLM には形状を描かせない**。LLM（Copilot Studio・Claude）は会話から「仕様JSON」を作るまで。
  形状・数量・チェックは本エンジンが決まった処理で作るので、同じ入力なら必ず同じ結果になる
- **自動チェックで一次スクリーニング**。クレーンの作業半径不足・越境旋回・ゲート前の閉塞などを機械的に拾い、
  人は判断が必要なところだけを見る
- **自動作成は「たたき台」**。施工計画・構造計算・法令確認は担当者が行う

## すぐ試す

```bash
pip install -r requirements.txt

# 簡易入力（Copilot Studio から来る形）：ゲート・事務所・クレーンを自動配置
python -m kasetsu samples/simple_request.json -o out/

# 詳細入力（L字の建物、ゲート位置・クレーン位置を指定）
python -m kasetsu samples/office_6f.json -o out/

# テスト
python -m pytest -q tests
```

終了コード：`0`=OK、`1`=要修正（ERRORあり、IFCは出力する）、`2`=入力エラー

## 入力は2種類

| 種類 | スキーマ | 使いどころ |
|---|---|---|
| 簡易入力 | `schema/simple_request.schema.json` | Teams のチャット。敷地・建物は矩形、ゲート方角だけ指定、残りは自動配置 |
| 詳細入力 | `schema/kasetsu_spec.schema.json` | 変形敷地・L字の建物、位置を指定したいとき。簡易入力を展開した `*_spec.json` を手直ししてもよい |

### 自動配置のルール（`kasetsu/simple.py`）

- **車両ゲート**：指定した方角の辺で、足場の正面を外した広い区間の中央に W=8m（取れなければ 6m）
- **現場事務所**：敷地の4隅のうち、足場・ゲート前面の搬入スペース（奥行8m）にかからず、ゲートに最も近い隅
- **タワークレーン**：足場外側から3m離した4辺中央の候補のうち、必要な作業半径が最小になる位置。
  作業半径は5m刻みで切り上げ、マストは足場最上部+8m以上

## 自動チェック（`kasetsu/checks.py`）

| レベル | 内容 |
|---|---|
| ERROR | 建物・足場が敷地外 / 事務所が仮囲い外・建物や足場と干渉 / クレーン据付位置が敷地外・足場上・事務所上 / ゲート前面を事務所・クレーンがふさぐ / ゲートが辺からはみ出す・重なる |
| WARNING | クレーン作業半径の不足 / ジブの越境旋回 / マスト高さ不足 / 足場と仮囲いの離れ0.6m未満 / 車両ゲートなし |
| INFO | クレーンが建物・足場全体をカバー |

基準値（離れ・搬入スペース奥行・マスト余裕など）は定数にしてある。社内基準に合わせて調整すること。

## 構成

```
kasetsu/
  model.py        仕様の読込・検証・既定値、足場/仮囲い/ゲートのレイアウト計算
  simple.py       簡易入力 → 詳細仕様（自動配置）
  checks.py       自動チェック
  ifc_builder.py  IFC4 生成（レイヤー・色・プロパティセット KS_仮設共通）
  quantities.py   数量集計 → CSV
  plan_svg.py     平面プレビュー SVG
  pipeline.py     1件分の処理（generate）
worker/folder_worker.py      inbox フォルダ監視ワーカー（OneDrive 同期フォルダで動かす）
copilot/copilot_studio_design.md   Copilot Studio・Power Automate の組み方
archicad/import_guide_ac28.md      Archicad 28 への取り込み手順・既知の制約・次の段階
```

## ロードマップ

1. **今**：IFC 生成 + 自動チェック + フォルダ監視ワーカー（本PoC）
2. **Copilot Studio 導入時**：`copilot/copilot_studio_design.md` のとおりにフロー2本とエージェントを作る
3. **実案件での検証**：過去案件3〜5件の仮設計画図と比べ、数量の差・配置ルールのずれを洗い出して定数を調整
4. **Archicad ライブ連携**：JSON API + Tapir で社内テンプレートのネイティブ要素・GDL 仮設部品として作図
5. **拡張**：足場の実割付（1829/1524/1219/914）、壁つなぎ・朝顔、工程（設置期間）を使った4Dステップ表示
