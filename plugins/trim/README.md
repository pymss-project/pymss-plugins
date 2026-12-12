# Trim silence

Cut the silent head and tail of audio files without splitting the middle.

Version: `0.1.0`. Plugin ID: `kirito0000001.trim`.

Install this directory through Studio's plugin marketplace, or use `pymss install ./plugins/trim` from a local checkout. The built Studio page is `ui/dist/index.html`; edit its source under `ui/src/`. Python processing lives directly under `backend/`.

Operations:

- `kirito0000001.trim.tool`: Trim silence.

## 与「音频切片」的区别

`slicer` 按静音把文件切成多段；本插件只处理首尾：找到第一处、最后一处持续超过阈值的
声音，把两端静音削掉，中间停顿全部保留。每个文件单独测量，因此不需要按固定毫秒数去凑。

参数（页面上的六个数字）：

| 参数 | 默认 | 含义 |
| --- | --- | --- |
| `threshold` | -45 dB | 静音阈值 |
| `keepHead` | 0 ms | 开头额外保留的静音 |
| `keepTail` | 0 ms | 结尾额外保留的静音 |
| `minRun` | 30 ms | 最短持续：声音至少连续多久才算正文起止 |
| `hopSize` | 10 ms | 能量检测步长 |
| `fadeIn` / `fadeOut` | 0 ms | 线性淡入淡出 |

输出文件名为 `<原名>_trimmed_<起始ms>-<结束ms>.<格式>`，重复时自动追加序号，不覆盖已有文件。
