"""Independent Studio head/tail silence trimmer plugin."""


def _trim_tool(request):
    from .backend.trim import trim_audio

    return trim_audio(request)


def setup(plugin):
    from pymss.plugins.kit import register_tool

    register_tool(plugin, "kirito0000001.trim.tool", _trim_tool, title="Trim silence", tool="trim")
