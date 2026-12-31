from speech.terminal import VoxRelay


def visible(terminal: VoxRelay) -> str:
    return "\n".join(
        strip.text for strip in terminal.screen._compositor.render_strips()
    )
