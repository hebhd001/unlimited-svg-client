#!/usr/bin/env python3
"""Unlimited-SVG 服务入口（兼容壳）。

真正的代码已经拆到 unlimited_svg/ 包里。这个文件只做两件事：
  1. 原样再导出旧名字，保证 `import web_vllm` 的老脚本不炸；
  2. 提供 `python web_vllm.py` 启动方式。

新代码请直接 import 对应子模块，不要再往这里加东西。
"""

from unlimited_svg.config import (
    VLLM, MODEL, PORT, SIZE, TILE_NATIVE, RETRY_SIZE, TILE_OV, TILE_WORKERS, STITCH,
    UPSCALE_MAX_PX, MAX_UPLOAD, DN_MAX_PX, DN_NLM_MAX_PX, MAX_TILES, BASE, MAXTOK, RP,
    TILE_PRE, TILE_STALL, TILE_HARD, LOOP_CHECK_FROM, LOOP_CHECK_EVERY, LOOP_WINDOW,
    SINGLE_CAP, DUMP_RAW, STREAM,
)
from unlimited_svg.state import (
    _lock, PROGRESS, _prog_lock, CANCEL, BUSY, _inflight, _inf_lock, LIVE, LIVE_SVG,
    _TL, TileTimeout, JobCanceled, _dump, RESULTS, META,
)
from unlimited_svg.jobs import (
    _kill_rec, job_begin, job_end, cancel_job, _watchdog, set_prog,
)
from unlimited_svg.imaging import (
    _odd, _denoise_custom, _parse_denoise, _dn_label, denoise, _block_std,
    analyze_image, recommend_dn, PRESET_TABLE, flatten_alpha, trim_box, trim_white,
    pick_size, to_data_url, img_to_data_url, size_for, pad_box, content_size,
    _parse_rot, rot_raw, preview_grid, compare_base,
)
from unlimited_svg.svgutil import (
    svg_canvas_side, svg_wh, _D_RE, _D_CNT, _path_pts, crop_svg_canvas, _rename_ids,
    strip_loop, VOID_OK, close_svg,
)
from unlimited_svg.tiling import (
    _ink_profile, quiet_cuts, _cut_positions, _NUM, _DTOK, _PATH_EL, _d_subpaths,
    _path_geo, _bridge_svg, _suture, split_region, split_tiles, pick_grid,
)
from unlimited_svg.baking import (
    _BNUM, _BDTOK, _BCOORD, _BLENGTH, _BSEP, _bfnum, _bake_d, _bake_points,
    _bake_element, _BSKIP, _BINHERIT, _BINH_LEN, _bake_inherit, _bake_walk,
    _bake_groups,
)
from unlimited_svg.xmlfix import (
    _AMP, _TAG, _ATTR, _sanitize_xml, _inner_svg, _partial_svg, _dedup_tag,
    _dedup_attrs, _EMPTY_EL, _fix_xml, _VB_RE, _norm_viewbox, _PLACEHOLDER_FILLS,
    _drop_placeholder_bg, _svg_or_repair,
)
from unlimited_svg.llm import (
    _why_msg, call_vllm, _LOOP_RE, _loop_at_tail,
)
from unlimited_svg.pipeline import (
    _snap_tiled, _infer, _infer_retry, run_single, run_tiled,
)
from unlimited_svg.history import (
    HIST_DIR, hist_meta, hist_save, _hist_gc, hist_list, hist_delete, _safe_id,
    hist_dl_name, hist_zip,
)
from unlimited_svg.frontend import (
    HTML,
)
from unlimited_svg.server import (
    Handler, infer_job, job_runner, main,
)

if __name__ == "__main__":
    main()
