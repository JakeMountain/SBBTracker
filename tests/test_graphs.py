import tests  # noqa: F401  (isolates APPDATA first)

import unittest

import pandas as pd
from matplotlib.figure import Figure

from sbbtracker import graphs, stats
from tests.test_stats import random_matches


class StatsGraphsTest(unittest.TestCase):
    def test_every_graph_draws_with_and_without_games(self):
        for df in (pd.DataFrame(columns=stats.stats_columns), stats.normalize_types(random_matches(120))):
            for graph_type in graphs.graph_types:
                with self.subTest(graph=graph_type, games=len(df)):
                    ax = Figure().subplots()
                    graphs.stats_graph(df, graph_type, ax, 25)

    def test_mmr_zero_line_is_on_the_graph(self):
        ax = Figure().subplots()
        graphs.stats_graph(stats.normalize_types(random_matches(30)), graphs.mmr_change, ax, 25)
        self.assertTrue(any(list(line.get_ydata()) == [0, 0] for line in ax.get_lines()))


if __name__ == "__main__":
    unittest.main()
