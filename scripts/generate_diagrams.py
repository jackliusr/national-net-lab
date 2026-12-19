#!/usr/bin/env python3
"""Generate SVG/PNG topology diagrams and a Mermaid diagram from lab_model.py.

SVG output uses only the Python standard library. PNG output additionally uses
Pillow when it is installed; without Pillow the SVG and Mermaid files are still
generated.
"""

from __future__ import annotations

import argparse
import html
import sys
from dataclasses import dataclass
from pathlib import Path

import lab_model

STYLES = {
    "core": {"fill": "#dbeafe", "stroke": "#2563eb"},
    "gateway": {"fill": "#ede9fe", "stroke": "#7c3aed"},
    "regional": {"fill": "#ccfbf1", "stroke": "#0d9488"},
    "host": {"fill": "#fef3c7", "stroke": "#d97706"},
}
LINK_COLORS = {
    "core": "#475569",
    "gateway": "#7c3aed",
    "regional": "#0d9488",
    "lan": "#d97706",
}
TEXT_COLOR = "#0f172a"
MUTED_TEXT = "#475569"
FONT_FAMILY = "Helvetica, Arial, sans-serif"


@dataclass(frozen=True)
class Box:
    id: str
    x: float
    y: float
    w: float
    h: float
    title: str
    lines: tuple[str, ...]
    fill: str
    stroke: str


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    label: str
    color: str
    width: float = 2.0
    label_t: float = 0.5
    label_size: int = 10


@dataclass(frozen=True)
class Panel:
    x: float
    y: float
    w: float
    h: float
    title: str
    subtitle: str
    fill: str
    stroke: str


@dataclass(frozen=True)
class Scene:
    width: int
    height: int
    title: str
    subtitle: str
    boxes: tuple[Box, ...]
    edges: tuple[Edge, ...]
    panels: tuple[Panel, ...] = ()
    footnotes: tuple[str, ...] = ()


def make_box(name: str, x: float, y: float, role: str, lines: tuple[str, ...], *, w: float, h: float) -> Box:
    style = STYLES[role]
    return Box(
        id=name,
        x=x,
        y=y,
        w=w,
        h=h,
        title=name,
        lines=lines,
        fill=style["fill"],
        stroke=style["stroke"],
    )


def physical_scene() -> Scene:
    positions = {
        "core1": (680, 380),
        "core2": (880, 900),
        "core3": (1080, 380),
        "core4": (500, 690),
        "core5": (880, 610),
        "core6": (1260, 690),
        "gw1": (880, 140),
        "gw2": (880, 1150),
        "reg-north": (240, 380),
        "host-north": (130, 160),
        "reg-west": (240, 930),
        "host-west": (130, 1110),
        "reg-east": (1490, 250),
        "host-east": (1640, 110),
        "reg-south": (1490, 970),
        "host-south": (1640, 1120),
    }
    boxes: list[Box] = []
    for name, node in lab_model.NODES.items():
        x, y = positions[name]
        if node.role == "core":
            lines = (node.description, f"AS {node.asn} | lo {node.loopback}")
            box = make_box(name, x, y, node.group, lines, w=205, h=78)
        elif node.role == "gateway":
            role = "primary" if name == "gw1" else "backup"
            lines = (f"AS {node.asn} | {role}", f"{node.prefix} + default")
            box = make_box(name, x, y, node.group, lines, w=205, h=78)
        elif node.role == "regional":
            lines = (f"AS {node.asn} | {node.prefix}", f"host {node.host}")
            box = make_box(name, x, y, node.group, lines, w=205, h=78)
        else:
            lines = (node.prefix, f"GW {node.gateway}")
            box = make_box(name, x, y, node.group, lines, w=160, h=58)
        boxes.append(box)

    edges: list[Edge] = []
    for link in lab_model.LINKS:
        edges.append(Edge(
            source=link.a.node,
            target=link.b.node,
            label=lab_model.link_subnet(link),
            color=LINK_COLORS[link.kind],
            width=2.2 if link.kind == "core" else 2.0,
            label_size=9,
        ))

    return Scene(
        width=1800,
        height=1260,
        title="National Backbone Lab - Physical Topology",
        subtitle="6 core routers | 2 international gateways | 4 dual-homed regional networks | 4 regional hosts | edge labels show IP subnets",
        boxes=tuple(boxes),
        edges=tuple(edges),
        footnotes=(
            (
                "Colors: blue = core AS 65000 | purple = international gateways | teal = regional networks | amber = regional hosts. "
                "Core links run OSPF area 0; gateway and regional attachments use eBGP."
            ),
        ),
    )


def routing_scene() -> Scene:
    gateway_positions = {"gw1": (860, 195), "gw2": (1420, 195)}
    core_positions = {
        "core5": (170, 475),
        "core4": (450, 475),
        "core1": (720, 475),
        "core3": (1000, 475),
        "core2": (1280, 475),
        "core6": (1550, 475),
    }
    regional_positions = {
        "reg-west": (300, 770),
        "reg-north": (600, 770),
        "reg-east": (900, 770),
        "reg-south": (1420, 770),
    }

    boxes: list[Box] = []
    for name in lab_model.GATEWAY_NODES:
        node = lab_model.NODES[name]
        x, y = gateway_positions[name]
        role = "primary" if name == "gw1" else "backup"
        lines = (f"AS {node.asn} | {role}", f"{node.prefix} + default")
        boxes.append(make_box(name, x, y, "gateway", lines, w=250, h=80))
    for name, (x, y) in core_positions.items():
        node = lab_model.NODES[name]
        lines = (node.description, f"AS {node.asn} | lo {node.loopback}")
        boxes.append(make_box(name, x, y, "core", lines, w=230, h=80))
    for name in lab_model.REGIONAL_NODES:
        node = lab_model.NODES[name]
        x, y = regional_positions[name]
        lines = (f"AS {node.asn} | {node.prefix}", "dual-homed eBGP")
        boxes.append(make_box(name, x, y, "regional", lines, w=270, h=80))

    edges: list[Edge] = []
    for link in lab_model.LINKS:
        if link.kind == "gateway":
            core_name, gateway_name = (
                (link.a.node, link.b.node) if lab_model.NODES[link.a.node].role == "core" else (link.b.node, link.a.node)
            )
            local_pref = "LP 200" if gateway_name == "gw1" else "LP 100"
            edges.append(Edge(
                source=gateway_name,
                target=core_name,
                label=f"eBGP | 0/0 {local_pref}",
                color=LINK_COLORS["gateway"],
                width=2.4,
                label_t=0.42,
                label_size=10,
            ))
        elif link.kind == "regional":
            core_name, region_name = (
                (link.a.node, link.b.node) if lab_model.NODES[link.a.node].role == "core" else (link.b.node, link.a.node)
            )
            edges.append(Edge(
                source=region_name,
                target=core_name,
                label="eBGP",
                color=LINK_COLORS["regional"],
                width=2.2,
                label_t=0.5,
                label_size=10,
            ))

    panels = (
        Panel(
            x=680, y=80, w=940, h=175,
            title="International gateways",
            subtitle="eBGP AS 65101 / 65102 | advertise default 0/0 to core | originate 203.0.113.0/24 and 198.51.100.0/24",
            fill="#faf5ff", stroke="#7c3aed",
        ),
        Panel(
            x=45, y=330, w=1710, h=230,
            title="National backbone - AS 65000",
            subtitle="OSPF area 0 over 10 point-to-point core links (hello 1s / dead 4s) | iBGP full mesh over loopbacks (keepalive 3s / hold 9s)",
            fill="#eff6ff", stroke="#2563eb",
        ),
        Panel(
            x=45, y=640, w=1710, h=175,
            title="Regional networks",
            subtitle="Each regional AS is dual-homed to two core routers | advertises one /24 | receives 0/0 plus national and international routes",
            fill="#f0fdfa", stroke="#0d9488",
        ),
    )
    return Scene(
        width=1800,
        height=925,
        title="National Backbone Lab - Routing Architecture",
        subtitle="BGP policy and IGP design: eBGP at gateways and regional edges, OSPF area 0 and iBGP full mesh inside AS 65000",
        boxes=tuple(boxes),
        edges=tuple(edges),
        panels=panels,
        footnotes=(
            "Gateways: eBGP with the core. Core applies local-preference 200 to gw1 routes and 100 to gw2 routes, so gw1 is primary and gw2 is backup.",
            "Regional ASes: dual-homed eBGP; core routers filter regional advertisements to the regional /24 and send default-originate toward each regional neighbor.",
            "Core AS 65000: OSPF area 0 on core links; iBGP full mesh over loopbacks with next-hop-self and prefix filtering on eBGP boundaries.",
        ),
    )


def node_text_positions(box: Box) -> list[tuple[str, float, int, bool]]:
    """Return (text, y, font_size, bold) entries vertically centered in a box."""
    line_height = 15
    count = len(box.lines)
    title_y = box.y - (count * line_height) / 2 - 1
    entries: list[tuple[str, float, int, bool]] = [(box.title, title_y, 14, True)]
    for index, line in enumerate(box.lines):
        entries.append((line, title_y + 20 + index * line_height, 11, False))
    return entries


def box_by_id(scene: Scene) -> dict[str, Box]:
    return {box.id: box for box in scene.boxes}


def edge_label_point(scene: Scene, edge: Edge) -> tuple[float, float]:
    boxes = box_by_id(scene)
    source = boxes[edge.source]
    target = boxes[edge.target]
    return (
        source.x + edge.label_t * (target.x - source.x),
        source.y + edge.label_t * (target.y - source.y),
    )


def render_svg(scene: Scene, path: Path) -> None:
    esc = lambda value: html.escape(str(value), quote=True)
    parts = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{scene.width}" height="{scene.height}" '
            f'viewBox="0 0 {scene.width} {scene.height}" font-family="{FONT_FAMILY}">'
        ),
        '  <rect width="100%" height="100%" fill="#ffffff"/>',
    ]

    for panel in scene.panels:
        parts.append(
            f'  <rect x="{panel.x}" y="{panel.y}" width="{panel.w}" height="{panel.h}" rx="18" '
            f'fill="{panel.fill}" stroke="{panel.stroke}" stroke-width="1.6"/>'
        )

    for edge in scene.edges:
        boxes = box_by_id(scene)
        source = boxes[edge.source]
        target = boxes[edge.target]
        parts.append(
            f'  <line x1="{source.x}" y1="{source.y}" x2="{target.x}" y2="{target.y}" '
            f'stroke="{edge.color}" stroke-width="{edge.width}" stroke-linecap="round"/>'
        )

    for box in scene.boxes:
        x = box.x - box.w / 2
        y = box.y - box.h / 2
        parts.append(
            f'  <rect x="{x}" y="{y}" width="{box.w}" height="{box.h}" rx="12" '
            f'fill="{box.fill}" stroke="{box.stroke}" stroke-width="1.6"/>'
        )
        for text, text_y, size, bold in node_text_positions(box):
            weight = ' font-weight="700"' if bold else ""
            parts.append(
                f'  <text x="{box.x}" y="{text_y}" font-size="{size}"{weight} '
                f'fill="{TEXT_COLOR}" text-anchor="middle" dominant-baseline="middle">{esc(text)}</text>'
            )

    for panel in scene.panels:
        parts.append(
            f'  <text x="{panel.x + 20}" y="{panel.y + 26}" font-size="15" font-weight="700" '
            f'fill="{panel.stroke}" stroke="#ffffff" stroke-width="4" paint-order="stroke" '
            f'stroke-linejoin="round" text-anchor="start" dominant-baseline="middle">{esc(panel.title)}</text>'
        )
        parts.append(
            f'  <text x="{panel.x + 20}" y="{panel.y + 45}" font-size="10.5" '
            f'fill="{MUTED_TEXT}" stroke="#ffffff" stroke-width="4" paint-order="stroke" '
            f'stroke-linejoin="round" text-anchor="start" dominant-baseline="middle">{esc(panel.subtitle)}</text>'
        )

    for edge in scene.edges:
        label_x, label_y = edge_label_point(scene, edge)
        parts.append(
            f'  <text x="{label_x:.1f}" y="{label_y:.1f}" font-size="{edge.label_size}" '
            f'fill="#334155" stroke="#ffffff" stroke-width="4" paint-order="stroke" stroke-linejoin="round" '
            f'text-anchor="middle" dominant-baseline="middle">{esc(edge.label)}</text>'
        )

    parts.append(
        f'  <text x="{scene.width / 2}" y="28" font-size="24" font-weight="700" '
        f'fill="{TEXT_COLOR}" text-anchor="middle">{esc(scene.title)}</text>'
    )
    parts.append(
        f'  <text x="{scene.width / 2}" y="51" font-size="12.5" '
        f'fill="{MUTED_TEXT}" text-anchor="middle">{esc(scene.subtitle)}</text>'
    )
    for index, note in enumerate(scene.footnotes):
        note_y = scene.height - 18 - (len(scene.footnotes) - 1 - index) * 20
        parts.append(
            f'  <text x="32" y="{note_y}" font-size="11" fill="{MUTED_TEXT}" '
            f'text-anchor="start">{esc(note)}</text>'
        )

    parts.append("</svg>")
    path.write_text("\n".join(parts) + "\n")


def _find_font_file(bold: bool) -> str | None:
    names = ["DejaVuSans-Bold.ttf", "DejaVuSans.ttf"] if bold else ["DejaVuSans.ttf"]
    directories = [
        "/usr/share/fonts/truetype/dejavu",
        "/usr/share/fonts/dejavu",
        "/usr/share/fonts/TTF",
        "/Library/Fonts",
        "C:/Windows/Fonts",
    ]
    for directory in directories:
        for name in names:
            candidate = Path(directory) / name
            if candidate.exists():
                return str(candidate)
    return None


def render_png(scene: Scene, path: Path, *, scale: int = 2) -> bool:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        print(f"WARN: Pillow not installed; skipping PNG rendering for {path.name}", file=sys.stderr)
        return False

    image = Image.new("RGB", (scene.width * scale, scene.height * scale), "#ffffff")
    draw = ImageDraw.Draw(image)
    font_cache: dict[tuple[int, bool], ImageFont.ImageFont] = {}

    def load_font(size: int, bold: bool = False):
        key = (size, bold)
        if key in font_cache:
            return font_cache[key]
        font_file = _find_font_file(bold)
        pixel_size = round(size * scale)
        if font_file:
            font = ImageFont.truetype(font_file, pixel_size)
        else:
            try:
                font = ImageFont.load_default(size=pixel_size)
            except TypeError:
                font = ImageFont.load_default()
        font_cache[key] = font
        return font

    def pt(value: float) -> float:
        return value * scale

    for panel in scene.panels:
        draw.rounded_rectangle(
            [pt(panel.x), pt(panel.y), pt(panel.x + panel.w), pt(panel.y + panel.h)],
            radius=pt(18),
            fill=panel.fill,
            outline=panel.stroke,
            width=max(1, round(1.6 * scale)),
        )

    boxes = box_by_id(scene)
    for edge in scene.edges:
        source = boxes[edge.source]
        target = boxes[edge.target]
        draw.line(
            [(pt(source.x), pt(source.y)), (pt(target.x), pt(target.y))],
            fill=edge.color,
            width=max(1, round(edge.width * scale)),
        )

    for box in scene.boxes:
        draw.rounded_rectangle(
            [
                pt(box.x - box.w / 2),
                pt(box.y - box.h / 2),
                pt(box.x + box.w / 2),
                pt(box.y + box.h / 2),
            ],
            radius=pt(12),
            fill=box.fill,
            outline=box.stroke,
            width=max(1, round(1.6 * scale)),
        )
        for text, text_y, size, bold in node_text_positions(box):
            draw.text(
                (pt(box.x), pt(text_y)),
                text,
                font=load_font(size, bold),
                fill=TEXT_COLOR,
                anchor="mm",
            )

    for panel in scene.panels:
        title_font = load_font(15, True)
        subtitle_font = load_font(10.5)
        title_box = draw.textbbox((pt(panel.x + 20), pt(panel.y + 26)), panel.title, font=title_font, anchor="lm")
        subtitle_box = draw.textbbox((pt(panel.x + 20), pt(panel.y + 45)), panel.subtitle, font=subtitle_font, anchor="lm")
        header_left = min(title_box[0], subtitle_box[0]) - pt(6)
        header_top = min(title_box[1], subtitle_box[1]) - pt(3)
        header_right = max(title_box[2], subtitle_box[2]) + pt(6)
        header_bottom = max(title_box[3], subtitle_box[3]) + pt(3)
        draw.rounded_rectangle(
            [header_left, header_top, header_right, header_bottom],
            radius=pt(6),
            fill=panel.fill,
        )
        draw.text(
            (pt(panel.x + 20), pt(panel.y + 26)),
            panel.title,
            font=title_font,
            fill=panel.stroke,
            anchor="lm",
        )
        draw.text(
            (pt(panel.x + 20), pt(panel.y + 45)),
            panel.subtitle,
            font=subtitle_font,
            fill=MUTED_TEXT,
            anchor="lm",
        )

    for edge in scene.edges:
        label_x, label_y = edge_label_point(scene, edge)
        font = load_font(edge.label_size)
        left, top, right, bottom = draw.textbbox((0, 0), edge.label, font=font)
        pad_x = pt(4)
        pad_y = pt(2)
        width = (right - left) + 2 * pad_x
        height = (bottom - top) + 2 * pad_y
        center_x, center_y = pt(label_x), pt(label_y)
        draw.rounded_rectangle(
            [center_x - width / 2, center_y - height / 2, center_x + width / 2, center_y + height / 2],
            radius=pt(3),
            fill="#ffffff",
        )
        draw.text((center_x, center_y), edge.label, font=font, fill="#334155", anchor="mm")

    draw.text(
        (pt(scene.width / 2), pt(28)),
        scene.title,
        font=load_font(24, True),
        fill=TEXT_COLOR,
        anchor="mm",
    )
    draw.text(
        (pt(scene.width / 2), pt(51)),
        scene.subtitle,
        font=load_font(12.5),
        fill=MUTED_TEXT,
        anchor="mm",
    )
    for index, note in enumerate(scene.footnotes):
        note_y = scene.height - 18 - (len(scene.footnotes) - 1 - index) * 20
        draw.text((pt(32), pt(note_y)), note, font=load_font(11), fill=MUTED_TEXT, anchor="lm")

    image.save(path)
    return True


def mermaid_diagram() -> str:
    mermaid_regional = {
        "reg-north": "reg_north",
        "reg-south": "reg_south",
        "reg-east": "reg_east",
        "reg-west": "reg_west",
    }
    mermaid_host = {
        "host-north": "host_north",
        "host-south": "host_south",
        "host-east": "host_east",
        "host-west": "host_west",
    }
    core_short = {
        "core1": "North",
        "core2": "South",
        "core3": "East",
        "core4": "West",
        "core5": "Central hub",
        "core6": "Southeast",
    }
    lines = [
        "flowchart TB",
        "  %% Generated by scripts/generate_diagrams.py",
        "  classDef gateway fill:#ede9fe,stroke:#7c3aed,color:#1f2937,stroke-width:1.5px;",
        "  classDef core fill:#dbeafe,stroke:#2563eb,color:#1f2937,stroke-width:1.5px;",
        "  classDef regional fill:#ccfbf1,stroke:#0d9488,color:#1f2937,stroke-width:1.5px;",
        "  classDef host fill:#fef3c7,stroke:#d97706,color:#1f2937,stroke-width:1.5px;",
        "",
        '  subgraph GW["International gateways"]',
        "    direction LR",
        '    gw1["gw1<br/>AS 65101 | primary<br/>203.0.113.0/24<br/>default-originate LP 200"]:::gateway',
        '    gw2["gw2<br/>AS 65102 | backup<br/>198.51.100.0/24<br/>default-originate LP 100"]:::gateway',
        "  end",
        "",
        '  subgraph CORE["Core AS 65000 - OSPF area 0 + iBGP full mesh over loopbacks"]',
        "    direction LR",
    ]
    for name in lab_model.CORE_NODES:
        node = lab_model.NODES[name]
        lines.append(f'    {name}["{name}<br/>{core_short[name]}<br/>{node.loopback}"]:::core')
    lines.extend([
        "  end",
        "",
        '  subgraph REG["Dual-homed regional networks"]',
        "    direction LR",
    ])
    for name in lab_model.REGIONAL_NODES:
        node = lab_model.NODES[name]
        lines.append(f'    {mermaid_regional[name]}["{name}<br/>AS {node.asn}<br/>{node.prefix}"]:::regional')
    lines.extend([
        "  end",
        "",
        '  subgraph HOSTS["Regional hosts"]',
        "    direction LR",
    ])
    for name in lab_model.HOST_NODES:
        node = lab_model.NODES[name]
        lines.append(f'    {mermaid_host[name]}["{name}<br/>{node.prefix}<br/>GW {node.gateway}"]:::host')
    lines.extend([
        "  end",
        "",
        "  %% eBGP gateway sessions",
        '  gw1 ==>|"eBGP | 0/0 LP 200"| core1',
        '  gw1 ==>|"eBGP | 0/0 LP 200"| core3',
        '  gw2 ==>|"eBGP | 0/0 LP 100"| core2',
        '  gw2 ==>|"eBGP | 0/0 LP 100"| core6',
        "",
        "  %% eBGP regional sessions",
    ])
    for link in lab_model.LINKS:
        if link.kind != "regional":
            continue
        core_name, region_name = (
            (link.a.node, link.b.node) if lab_model.NODES[link.a.node].role == "core" else (link.b.node, link.a.node)
        )
        lines.append(f'  {mermaid_regional[region_name]} ---|"eBGP"| {core_name}')
    lines.extend(["", "  %% Regional LAN segments"])
    for link in lab_model.LINKS:
        if link.kind != "lan":
            continue
        region_name, host_name = (
            (link.a.node, link.b.node) if lab_model.NODES[link.a.node].role == "regional" else (link.b.node, link.a.node)
        )
        lines.append(f'  {mermaid_regional[region_name]} --- {mermaid_host[host_name]}')
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate topology diagrams from the lab model")
    parser.add_argument("--svg-only", action="store_true", help="skip PNG rendering even if Pillow is available")
    args = parser.parse_args(argv)

    out_dir = lab_model.DIAGRAMS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    scenes = [
        ("physical-topology", physical_scene()),
        ("routing-architecture", routing_scene()),
    ]
    for stem, scene in scenes:
        svg_path = out_dir / f"{stem}.svg"
        render_svg(scene, svg_path)
        print(f"Wrote {svg_path.relative_to(lab_model.PROJECT_ROOT)}")
        if not args.svg_only:
            png_path = out_dir / f"{stem}.png"
            if render_png(scene, png_path):
                print(f"Wrote {png_path.relative_to(lab_model.PROJECT_ROOT)}")

    mermaid_path = out_dir / "topology.mmd"
    mermaid_path.write_text(mermaid_diagram())
    print(f"Wrote {mermaid_path.relative_to(lab_model.PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
