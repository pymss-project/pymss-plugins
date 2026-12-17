# Trim silence

Cut the silent head and tail of audio files without splitting the middle.

Version: `0.1.2`. Plugin ID: `pymss.trim`.

Install this directory through Studio's plugin marketplace, or use `pymss install ./plugins/trim` from a local checkout. The built Studio page is `ui/dist/index.html`; edit its source under `ui/src/`. Python processing lives directly under `backend/`.

Operations:

- `pymss.trim.tool`: Trim silence.

## 与「音频切片」的区别

`slicer` 按静音把文件切成多段；本插件只处理首尾：找到第一处、最后一处持续超过阈值的
声音，把两端静音削掉，中间停顿全部保留。每个文件单独测量，因此不需要按固定毫秒数去凑。

> **注意：** 裁剪会改变每个文件的起点。同一首歌的人声、伴奏等分轨分别裁剪后，开头裁掉的时长可能不同，
> 重新叠放时将无法对齐。需要保持分轨同步时，请勿分别裁剪。

参数：

| 参数 | 默认 | 含义 |
| --- | --- | --- |
| `threshold` | -45 dB | 静音阈值 |
| `keepHead` | 0 ms | 开头额外保留的静音 |
| `keepTail` | 0 ms | 结尾额外保留的静音 |
| `minRun` | 30 ms | 最短持续：声音至少连续多久才算正文起止 |
| `hopSize` | 10 ms | 能量检测步长 |
| `fadeIn` / `fadeOut` | 0 ms | 线性淡入淡出 |
| `concurrency` | 4 | 同时处理的文件数，取值为 1 至 16 的整数。设为 1 时按顺序处理 |

检测逐声道进行，以最响的声道为准。没有检测到有效声音的文件会被跳过并列在结果中，其余文件照常输出；
所有文件都没有有效声音时，任务报错。

输出文件名为 `<原名>_trimmed_<起始ms>-<结束ms>.<格式>`，重复时自动追加序号，不覆盖已有文件。
