# 内嵌运行时来源说明

本目录下的 `scripts/` 与 `audio_sound/` 来自 **auto-cut-lite** 源码检出，
内嵌进本仓库后作为本包的一部分维护，运行不再依赖任何外部检出。

| 项目 | 值 |
|---|---|
| 来源仓库 | https://github.com/fengcong22/auto-cut-lite |
| 内嵌提交 | `44d137dcdeded2421ec8d12ec5e6d145efa784d7` |
| 内嵌日期 | 2026-12-08 |
| 许可证 | MIT，全文见本目录 `LICENSE` |

上游版权归 Auto-Cut Contributors 所有，按 MIT 条款随本目录保留版权声明。
自内嵌日期起，上游后续提交不会自动进入本仓库。

## 目录结构契约

以下结构不可随意改动，改动前先读本节：

- `scripts/jy_wrapper.py` 必须直接位于 `scripts/` 这一层。`scripts/utils/env_setup.py`
  与 `scripts/utils/skill_path.py` 会从调用者所在目录向上最多两级查找
  `<X>/scripts/jy_wrapper.py`，命中后把 `<X>`、`<X>/scripts`、`<X>/scripts/vendor`
  加入 `sys.path`。改名、压平或多套一层都会让整条导入链失效。
- `scripts/utils/` 与 `scripts/core/`是 PEP 420 命名空间包，**没有** `__init__.py`。
  本仓库其他位置不得出现同名的 `utils`、`core` 包，否则会遮蔽它们。
- `scripts/vendor/pyJianYingDraft/` 是 `import pyJianYingDraft` 的实际来源。
  其 `assets/` 下的两个 JSON 模板在新建草稿时必读，不可删除。
- `audio_sound/volc_asr.py` 必须在 `audio_sound` 包内导入（`from .config import ...`），
  `audio_sound/__init__.py` 与 `config.py` 必须保留。

## 运行依赖

在 Windows 上 `import jy_wrapper` 会经过
`utils/revision_runner` → `utils/revision_validation` → `utils/pointer_validation`
的顶层导入，因此即使只写草稿也需要：

`opencv-python`、`av`、`numpy`、`pymediainfo`、`uiautomation`（含 `comtypes`）。

`audio_sound.volc_asr` 只使用标准库与外部 `ffmpeg`，没有 pip 依赖。

上游 `default_volc_env_path` 在本目录下指向 `vendor/auto-cut-lite/.env`。本仓库调用时总是显式传入
凭据路径（默认仓库根目录的 `.local/volc-asr.env`，见 `auto_cut_slicing/runtime.py`），因此该默认值
不会生效；不要把凭据放进本目录。此约定未修改任何上游源文件。

## 本仓库对上游文件所做的改动

内嵌时未修改任何上游源文件。此后如在本目录内修改行为，须在此处逐条登记：
日期、文件、原因、对应测试。

## 同步与维护

内嵌时代结束，上游是本目录的历史来源而非同步对象。需要参考上游后续实现时，
手动比对并在此处记录差异，不要整体覆盖本目录。
