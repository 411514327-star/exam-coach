# 📚 考古題教練

輸入學校／課名／老師，載入考古題 → **引導式作答**（提示階梯，不直接給答案）→ 分析考古題難度與風格，**生成新題**。

## 功能
1. **選課**：內建題庫（`data/exams/`）或上傳自己的 PDF／txt 考古題。
2. **引導式作答**：提示 1→3 逐級加深、作答檢查、最後才看完整解答。
3. **風格分析與仿題**：分析考點、題型比例、難度、出題風格，依此生成新題並附解答與評分重點。

## 題庫檔名格式
`課名__老師__學期考試.txt`，題目用「第1題」「Q1」或「1.」開頭，系統會自動切題。
內建的是示範題庫（非真實考卷）。

## 本機執行
```bash
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # 填入 ANTHROPIC_API_KEY
streamlit run app.py
```
沒有設定 API key 時會進入 **Demo 模式**（預設回覆），方便離線展示。

## 部署（Streamlit Community Cloud）
1. 把專案推到 GitHub（`secrets.toml` 已被 `.gitignore` 排除，**不要 commit API key**）。
2. 到 share.streamlit.io → New app → 選此 repo、主檔 `app.py`。
3. Advanced settings → Secrets 貼上：`ANTHROPIC_API_KEY = "sk-ant-..."`。
4. 部署完成後的網址即為對外網址。

## 限制與未來擴充
- 目前不自動爬取學校考古題站（需登入且有版權疑慮），改為上傳或預載題庫。
- 未來：串接學生自建的共享題庫、錯題本、間隔複習。
