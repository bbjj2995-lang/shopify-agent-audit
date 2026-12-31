# shopify-agent-audit

[English](README.md) | 简体中文

一个基于纯静态 HTTP 的 Python 命令行工具，用来检查 Shopify 独立站对 AI 导购（Meta Muse、ChatGPT Shopping、Perplexity、Google AI Mode、Claude 等）的可读性，输出 Markdown + 独立 HTML 诊断书，并在末尾同时生成**中英文两版可直接发给 Coding Agent 落地修改的工单指令**。

不需要 LLM API Key，不需要无头浏览器，也不需要 Shopify 后台权限。

![诊断报告示例](docs/report-preview.png)

## 解决什么问题

很多 Shopify 独立站人眼看着很精致，但静态爬虫抓下来几乎什么关键决策信息都读不到：

- 尺码表、核心参数全画在详情页长图里，而且图片不写 `alt`
- 评论全靠前端 JS 插件（Judge.me / Loox / Yotpo 等）异步加载，静态 HTML 里显示 0 评论
- `JSON-LD` 缺少运费（`shippingDetails`）、退货政策（`hasMerchantReturnPolicy`）或 `gtin`
- `/agents.md` 返回的是 HTTP 200 HTML 软 404，而不是纯文本 Markdown
- Cloudflare / WAF 或 `X-Robots-Tag: noai` 静默拦截爬虫

这个脚本用几秒钟跑完静态层检查，给出 100 分制分项诊断，并根据实测到的主题名、评论插件、币种和政策天数动态生成改法。

## 安装与使用

需要 Python 3.10+，只依赖 `requests` 和 `beautifulsoup4`。

```bash
pip install -r requirements.txt
# 或者安装为命令行工具：
pip install .
```

运行体检：

```bash
# 默认生成中文诊断书（Markdown + 可打印 HTML）
python audit.py https://your-store.com

# 生成英文诊断书
python audit.py https://your-store.com --lang en
```

运行后会在当前目录生成 `diagnosis_<域名>.md` 和 `diagnosis_<域名>.html`。用浏览器打开 `.html` 即可查看或直接打印为 PDF。

### 常用参数

```bash
# 多站横向对比（生成对比榜单）
python audit.py https://your-store.com https://competitor.com

# 抽样 10 个商品并导出结构化 JSON
python audit.py https://your-store.com -n 10 --json report.json

# 跳过 /products.json，直接体检指定商品页
python audit.py https://your-store.com -n 0 --product-url https://your-store.com/products/flagship-item

# 作为 CI 质量门禁（不达标返回退出码 1）
python audit.py https://your-store.com --min-score 80 --fail-on-p0

# 仅输出 Markdown
python audit.py https://your-store.com --no-html -o report.md
```

## 检测维度（100 分制）

| 维度 | 满分 | 检查项 |
| :--- | :---: | :--- |
| **入口与抓取层** | 20 | `/robots.txt` 对 7 个主流 AI 爬虫的放行规则（RFC 9309 `*` / `$`）、WAF / 密码锁 / `noindex` / `noai`、`/sitemap.xml`、`/agents.md`、`/llms.txt`（识别 HTML 软 404） |
| **结构化商品数据层** | 25 | `/products.json`（失败时自动回退 `/sitemap.xml` 与单品 `.json`）、`JSON-LD` 11 项关键字段、兼容多币种的价格一致性比对 |
| **内容可读性与图文陷阱层** | 25 | 重图轻文与尺码/参数图文件名识别（自动过滤 Shipping/Returns 折叠栏防误报）、图片 `alt` 覆盖率、纯文本规格表、`FAQPage` 与 FAQ 区块 |
| **导购决策与信任信号层** | 20 | 首页 `Organization` / `OnlineStore` 与 `sameAs` 链接、静态 HTML 评论可见性、4 大标准政策页（仅在正文区域检查具体天数）、URL Handle 与变体命名规范 |
| **元数据与基础规范层** | 10 | Canonical、OpenGraph、Meta 描述长度 |

报告同时自带三块实用输出：

- **AI 导购视角模拟（Agent View）**：还原静态爬虫抓完主推商品页后实际看到的字段卡片，标红盲区。
- **Meta Muse 专项适配评估**：专门检查 `Meta-ExternalAgent` 放行、Shop Pay 聊天内结账信号、`product_type` 标准类目、描述前 6,000 字符硬参数、标题清晰度与多变体专属图映射。
- **中英双语三轨制 Agent 落地工单**：每次生成报告都同时输出**中文版**和**英文版**两套提示词（HTML 底部各自带一键复制按钮），自动填入检出的主题、评论插件、币种与缺失字段，拆成 **Track A（主题 `.liquid` 代码增量 Patch）**、**Track B（Shopify 后台/插件设置）**、**Track C（改代码前需商家确认的真实数据表）**，可直接粘给 Cursor / Claude Code 等工具开工。

## 运行测试

```bash
python -m unittest -v test_audit.py
```

## 检测边界

- 不执行前端 JS，不绕过 Cloudflare / WAF（被拦截会直接标为 P0 问题）。
- 不调用视觉模型做图片 OCR（靠图文比、缺失 `alt`、参数/尺码图文件名启发式定位）。
- 不直接测 ChatGPT / Perplexity 的实时推荐排名。
- 不测试交互式结账流程（游客结账、Shop Pay、CAPTCHA 等）。

## 开源协议

MIT
