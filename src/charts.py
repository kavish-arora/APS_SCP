import pandas as pd
import plotly.express as px
from .config import PRIORITY_COLOURS, PRIORITY_ORDER


def gantt_figure(sch, names, proc_names, horizon_end=None, height=None):
    g = sch.copy()
    g["Machine"] = g.machine_code.map(lambda c: f"{c} {names[c]}"); g["Process"] = g.process_code.map(proc_names)
    g["Priority"] = g.priority_level; g["Order"] = g.order_id.astype(str); g["Hours"] = (g.duration_min / 60).round(1)
    fig = px.timeline(g, x_start="start_time", x_end="end_time", y="Machine", color="Priority", color_discrete_map=PRIORITY_COLOURS, category_orders={"Priority": PRIORITY_ORDER},
                      hover_data={"Order": True, "Process": True, "Hours": True, "Machine": False})
    order = sorted(g.Machine.unique(), key=lambda s: int(s.split()[0][1:]))
    fig.update_yaxes(categoryorder="array", categoryarray=order[::-1], title=None)
    fig.update_layout(height=height or max(340, 30 * len(order) + 110), margin=dict(l=0, r=0, t=20, b=0), plot_bgcolor="#FFFFFF")
    if horizon_end is not None: fig.add_vline(x=pd.Timestamp(horizon_end), line_dash="dash", line_color="#D9534F")
    return fig
