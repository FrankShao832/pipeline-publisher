# Pipeline Publisher

Publishing for VFX/animation pipelines: copy a file out of a DCC to the path the convention decides, and record it. No uploads, no asset browser to hunt through — a published version is a file at a predictable path.

> **Version / 版本：2.4.0** — Python 3.11 + PySide6, 133 tests
> **Status / 状态：** development preview · 开发预览

## 它到底做什么 / What It Actually Does

**Publishing is a copy.** The source file is copied byte-for-byte to

```
<publish_root>/<show>/<seq>/<shot>/<department>[/<dcc>]/<type>/v<NNN>/<file>
```

**发布就是复制。** 源文件逐字节复制到上面的路径。所以一个已发布版本在 Finder 里能看见、在 git 里能 diff、不查数据库也能找到。`dcc` 段只在同部门拥有多个应用时出现：工作在 `lighting/` 的镜头发布到 `lighting/cache/`，工作在 `fx/houdini/` 的发布到 `fx/houdini/...`。

**The path is computed, never typed.** Department and DCC come from the launch context Pipeline Hatch injects into the DCC process. The publish type comes from the file extension, not from a dropdown the artist has to get right:

**路径是算出来的，不是手填的。** 部门与 DCC 来自启动器注入进程的上下文；产物类型由扩展名决定，不靠下拉框：

| extension / 扩展名 | type / 类型 |
|:--|:--|
| `.usd` `.usda` `.usdc` `.usdz` | `CACHE` |
| `.abc` `.bgeo` | `CACHE` |
| `.hip` `.hipnc` `.ma` `.nk` | `SCRIPT` |

**Version counters are scoped to the directory.** The scope is `<department>[/<dcc>]/<type>/` — the counter lives in the tree, so two departments can both be at `v001` and neither can collide.

**版本计数按目录划分。** 作用域是 `<department>[/<dcc>]/<type>/`，计数器住在树里——两个部门各从 `v001` 开始，互不撞号。

**Cache publishes resolve the artifact for you.** Choosing `Cache` while the source is still `<name>.hip` can only produce a `.hip` inside a cache folder. Instead of silently copying the wrong file, the publisher looks for the exported artifact beside the work file, names it, and asks before switching the source over. When there is nothing there, it says so and refuses. The DCC still owns the export; this only decides *which file to copy*.

**缓存发布会替你找到产物。** 源文件还是 `<name>.hip` 时选 `Cache`，只会把 `.hip` 塞进缓存目录。发布器不会静默复制错文件：它在工作文件旁边找到导出的产物、报出名字，问过你才切换来源；找不到就说明并拒绝。导出仍归 DCC 管，这里只决定**复制哪个文件**。

**DCCs flush before publishing.** Houdini, Maya and Nuke each have a pre-publish hook, because "publish" means "copy what is on disk": without a flush the newest work stays in memory and the publisher copies a stale file while reporting success. The hook is skipped when the publish source is not the live session, so publishing an exported USD cache does not hijack the scene.

**发布前先落盘。** Houdini / Maya / Nuke 都挂了 pre-publish hook——"发布"就是"复制磁盘上的文件"，不落盘就会把上一次保存的旧文件当新版本发出去还报成功。来源不是当前会话时 hook 会跳过，发布导出的 USD 缓存不会劫持场景。

**Every publish can be recorded.** With the database enabled, a publish also creates or updates the asset row and its version, so Asset Manager shows the new version immediately.

**每次发布都可入库。** 开启数据库后，发布会同时创建/更新资产行与版本，Asset Manager 立刻能看到。

## 运行 / Running It

```bash
conda env create -f environment.yml      # or reuse the checked-out ./env / 或复用仓内 ./env
./env/bin/python -m publisher.main
```

In production it is not started by hand: Pipeline Hatch launches the DCC with `PIPELINE_PROJECT` / `PIPELINE_SEQUENCE` / `PIPELINE_SHOT` / `PIPELINE_DEPARTMENT` / `PIPELINE_DCC` in the environment, and the publisher is opened from the DCC's menu.

生产环境不手起：Pipeline Hatch 带着上述环境变量启动 DCC，发布器从 DCC 菜单打开。

## 测试 / Tests

```bash
./env/bin/python -m pytest -q            # 133 passed
```

The suite runs without a database and without a DCC: the file-system layer, the path builder, the department resolution and the cache lookup are all unit-tested in isolation.

测试不依赖数据库、不依赖 DCC：文件系统层、路径构造、部门解析、缓存查找全部隔离单测。

## 仓库结构 / Repository Layout

```
publisher/
  core/file_system/     path_builder.py · department_path.py · cache_lookup.py
  core/services/        publish_service.py
  dcc/                  houdini/ · maya/ · nuke/   (launcher + pre-publish hook / 启动与落盘钩子)
  ui/                   main_window · widgets/ · viewmodels
tests/                  133 tests
plan/                 working notes (local only, not tracked / 工作笔记，仅本地)
```

## 已知边界 / Known Gaps

- **Standalone launch reads a fallback context** (`fx/houdini`). Always start it from the launcher so department and DCC are real; the fallback exists so the window opens at all, not so it can be trusted.
  **独立启动读的是兜底上下文**（`fx/houdini`）。请一律从启动器进入，部门与 DCC 才是真的；兜底只为让窗口能打开，不是可信值。
- **The database counter is coarser than the disk counter, and publishing is a blunt copy.** On disk a version is scoped to (department[, dcc], publish type); in the asset database it belongs to the asset (`<shot>_<department>`), so two publish types of one department share a sequence. There is no queue, no retry and no review state: a large cache blocks the UI while it copies, and "approved" is not a concept here yet.
  **库里的版本计数比磁盘粗，发布也是硬复制。** 磁盘上版本按 (部门[, DCC], 类型) 划分；资产库里它属于资产（`<shot>_<department>`），所以同部门的两种产物共用一个序列。没有队列、没有重试、没有审核态：大缓存复制时会卡住界面，"approved" 在这里还不存在。

## 许可 / License

MIT — see [LICENSE](LICENSE).
MIT 许可 —— 见 [LICENSE](LICENSE)。
