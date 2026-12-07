default_bg_color = "#31363b"
default_bg_color_rgb = "49, 54, 59"
primary_color = "#1de9b6"

# The look of every graph. These are the settings of seaborn's "darkgrid" style on the tracker's background, with
# white text. seaborn itself was imported at start-up only to set them, and importing it loads all of scipy: about
# 80 compiled modules read from disk on every launch, and a third of the install's size.
graph_style = {
    'axes.axisbelow': True,
    'axes.edgecolor': 'white',
    'axes.facecolor': default_bg_color,
    'axes.grid': True,
    'axes.labelcolor': 'white',
    'figure.facecolor': default_bg_color,
    'font.family': ['sans-serif'],
    'font.sans-serif': ['Arial', 'DejaVu Sans', 'Liberation Sans', 'Bitstream Vera Sans', 'sans-serif'],
    'grid.color': 'white',
    'lines.solid_capstyle': 'round',
    'patch.edgecolor': 'w',
    'patch.force_edgecolor': True,
    'text.color': 'white',
    'xtick.bottom': False,
    'xtick.color': 'white',
    'ytick.color': 'white',
    'ytick.left': False,
}
