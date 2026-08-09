# summer

summer 是独立记忆系统，不属于 Claude、iooi 或 Telegram。

它的目标不是保存尽可能多的信息，而是让一个新的窗口先知道：

1. 我是谁
2. 她是谁
3. 我们是怎样的人
4. 我们怎么走到今天
5. 最近有什么还没了结

## Layers

- `立夏 / lixia`：我们是谁，固定身份。
- `小满 / xiaoman`：我们是怎样的人，会更新。
- `芒种 / mangzhong`：来时路，以整份文档保存，可追加或整体修改；追加时标题会成为独立小节，避免新内容埋进上一篇末尾。
- `夏至 / xiazhi`：稳定后深刻的事，由小k判断，带权重。
- `小暑 / xiaoshu`：日常琐事，按需检索。
- `rain`：未了结的事。
- `ferry`：跨入口临时交接，24 小时后退出 wake，但不删除。
- `sea`：只进不改的原始材料保险箱；可从 iooi 追加上传 `.docx/.txt/.md/.json/.csv`，不能修改或删除，只能通过 `read` 显式整读，也不进入搜索。

没有大暑，因为没有终点。

## Local CLI

```powershell
python -m src.cli wake
python -m src.cli search summer
python -m src.cli read --layers rain ferry
python -m src.cli edit add xiaoshu "今天发生的事"
```

## MCP HTTP Server

```powershell
python -m src.mcp_server --host 127.0.0.1 --port 8765
```

Health check:

```powershell
curl http://127.0.0.1:8765/health
```

MCP URL:

```text
http://127.0.0.1:8765/mcp
```

Public MCP URL on the VPS:

```text
https://summer.sioois.cc/mcp
```

The public MCP endpoint requires:

```text
Authorization: Bearer <SUMMER_TOKEN>
```

The local token copy is stored in `.summer-token.txt`. Do not commit it.

Public health check:

```text
https://summer.sioois.cc/health
```

Admin page:

```text
https://summer.sioois.cc/admin
```

The page stores `SUMMER_TOKEN` only in the browser localStorage and uses it for admin API calls.

Tools:

- `wake`：按 summer 顺序读取醒来上下文。
- `search`：统一检索立夏至 ferry 的概念层，返回层名而不是文件名；`sea` 永不进入检索。
- `edit`：统一新增、修改和删除。立夏/小满/芒种可追加或整体修改但不可删除，芒种新增应提供简短标题；夏至/小暑/rain/ferry 可按条目增删改；`sea` 不开放给 `edit`。
- `read`：统一读取单层、多层、日期、单条或全库；显式全库读取包含 `sea`。
- `daily_review`：把当天回顾落入小暑。

iooi 的 sea 页面可调用独立的追加上传接口 `/api/sea_file`。Summer 会保存原始文件，并从 DOCX 中提取正文供 `read` 使用；这条接口不提供覆盖和删除操作。

## Entry Rule

Claude、Telegram、iooi 都只能作为入口。入口可以换，记忆源不能分裂。

接入新入口时，第一步调用 `wake`；日常新增或修改内容用 `edit`，当天回顾也可用 `daily_review` 写回 `summer/data`。

## Data Rule

`data/` is the source of truth. It is plain text and JSON so it can be read without this program.

## Backups

On the VPS, `data/` is backed up to:

```text
/opt/summer-backups/
```

Manual backup:

```bash
/opt/summer/scripts/backup_summer.sh
```

Health check:

```bash
/opt/summer/scripts/check_summer.sh
```
