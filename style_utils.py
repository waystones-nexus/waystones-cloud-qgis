import math

from qgis.core import (
    Qgis, QgsWkbTypes,
    QgsSingleSymbolRenderer, QgsCategorizedSymbolRenderer, QgsGraduatedSymbolRenderer,
    QgsSimpleMarkerSymbolLayer, QgsSimpleLineSymbolLayer,
    QgsSimpleFillSymbolLayer, QgsLinePatternFillSymbolLayer,
    QgsVectorLayerSimpleLabeling, QgsMessageLog,
)

DEFAULT_COLOR = "#4A90D9"

_MM_TO_PX = 96.0 / 25.4   # ~3.7795 at 96 DPI
_PT_TO_PX = 96.0 / 72.0   # ~1.3333

# Scale denominator at zoom 0 in QGIS's vector-tile zoom maths
# (QgsVectorTileUtils::scaleToZoom); Waystones' zoom ranges use the same conversion.
_Z0_SCALE = 559082264.0287178

# Settings that belong to the layer, not to one class of a categorized or graduated style.
_LAYER_ONLY = ("outlineColor", "outlineWidth", "showOutline")


def _log_ignored(what: str, exc: Exception) -> None:
    # Same as log_utils.log_ignored; kept here so the tests can import this module on its own.
    QgsMessageLog.logMessage(f"{what}: {exc}", "Waystones Cloud", Qgis.MessageLevel.Info)


def _to_px(value: float, unit) -> float:
    """Convert a QGIS render-unit value to CSS/MapLibre pixels."""
    if unit == Qgis.RenderUnit.Pixels:
        return round(value, 2)
    if unit == Qgis.RenderUnit.Points:
        return round(value * _PT_TO_PX, 2)
    if unit == Qgis.RenderUnit.Inches:
        return round(value * 96.0, 2)
    # Millimeters, MapUnits, unknown → treat as mm
    return round(value * _MM_TO_PX, 2)


def scale_to_zoom(scale: float) -> int:
    """MapLibre zoom level for a QGIS scale denominator, as QGIS computes it, rounded:
    Waystones zoom ranges are whole levels."""
    return max(0, min(24, round(math.log2(_Z0_SCALE / scale) - 1)))


_PEN_DASH = {
    "solidline": "solid", "dashline": "dashed", "dotline": "dotted",
    "dashdotline": "dash-dot", "dashdotdotline": "dash-dot-dot",
}
_BRUSH_HATCH = {
    "horpattern": "horizontal", "verpattern": "vertical",
    "crosspattern": "cross", "bdiagpattern": "b_diagonal",
    "fdiagpattern": "f_diagonal", "diagcrosspattern": "diagonal_x",
}


def _symbol_settings(sym) -> dict:
    """The LayerStyle keys for a QGIS symbol, read from its first supported symbol
    layer. "color" is the symbol colour; the caller names it."""
    out: dict = {"color": sym.color().name()}
    opacity = sym.opacity()

    for i in range(sym.symbolLayerCount()):
        sl = sym.symbolLayer(i)

        if isinstance(sl, QgsSimpleMarkerSymbolLayer):
            out["pointOpacity"] = opacity
            # QGIS size() is the full diameter; circle-radius in MapLibre is radius
            out["pointSize"] = round(_to_px(sl.size(), sl.sizeUnit()) / 2, 2)
            stroke_w = sl.strokeWidth()
            out["outlineColor"] = sl.strokeColor().name()
            # strokeWidth=0 means cosmetic hairline (1 physical px)
            out["outlineWidth"] = 1.0 if stroke_w == 0 else round(_to_px(stroke_w, sl.strokeWidthUnit()), 2)
            shape_name = sl.shape().name.lower()
            if "square" in shape_name or "rectangle" in shape_name:
                out["pointIcon"] = "square"
            elif "triangle" in shape_name:
                out["pointIcon"] = "triangle"
            elif "star" in shape_name:
                out["pointIcon"] = "star"
            else:
                out["pointIcon"] = "circle"
            break

        elif isinstance(sl, QgsSimpleLineSymbolLayer):
            out["lineOpacity"] = opacity
            out["lineWidth"] = _to_px(sl.width(), sl.widthUnit())
            out["lineDash"] = _PEN_DASH.get(sl.penStyle().name.lower(), "solid")
            break

        elif isinstance(sl, QgsSimpleFillSymbolLayer):
            out["fillOpacity"] = opacity
            stroke = sl.strokeStyle()
            out["showOutline"] = stroke.name.lower() != "nopen"
            if out["showOutline"]:
                out["lineWidth"] = _to_px(sl.strokeWidth(), sl.strokeWidthUnit())
                out["lineDash"] = _PEN_DASH.get(stroke.name.lower(), "solid")
            hatch = _BRUSH_HATCH.get(sl.brushStyle().name.lower())
            if hatch:
                out["hatchStyle"] = hatch
            break

        elif isinstance(sl, QgsLinePatternFillSymbolLayer):
            out["fillOpacity"] = opacity
            out["hatchSpacing"] = _to_px(sl.distance(), sl.distanceUnit())
            angle = sl.lineAngle() % 180
            if angle < 5:
                out["hatchStyle"] = "horizontal"
            elif abs(angle - 90) < 5:
                out["hatchStyle"] = "vertical"
            elif abs(angle - 45) < 5:
                out["hatchStyle"] = "b_diagonal"
            else:
                out["hatchStyle"] = "f_diagonal"
            break

    return out


def _class_settings(sym) -> dict:
    """Settings for one class (category or range): the symbol's, minus layer-only keys."""
    if not sym:
        return {}
    return {k: v for k, v in _symbol_settings(sym).items() if k not in _LAYER_ONLY}


def _zoom_range(has_range, min_scale, max_scale) -> dict:
    """minZoom/maxZoom for a QGIS scale range. min_scale is the most zoomed-out scale
    (0 = no limit), max_scale the most zoomed-in one. Only a real True enables it."""
    if has_range is not True:
        return {}
    out = {}
    if isinstance(min_scale, (int, float)) and min_scale > 0:
        out["minZoom"] = scale_to_zoom(min_scale)
    if isinstance(max_scale, (int, float)) and max_scale > 0:
        out["maxZoom"] = scale_to_zoom(max_scale)
    return out


def _label_placement(layer, settings):
    """The Waystones placement mode for QGIS's label placement, per geometry type."""
    try:
        name = settings.placement.name
        gtype = layer.geometryType()
    except Exception:
        return None
    if not isinstance(name, str):
        return None
    name = name.lower()
    if gtype == Qgis.GeometryType.Line:
        return "curved" if name in ("curved", "perimetercurved") else "parallel"
    if gtype == Qgis.GeometryType.Polygon:
        return "horizontal" if name == "horizontal" else "around"
    if gtype == Qgis.GeometryType.Point:
        return "over" if name == "overpoint" else "around"
    return None


def renderer_to_layer_style(layer) -> dict:
    """Translate the layer's current QGIS renderer into a LayerStyle dict."""
    style: dict = {"type": "simple", "simpleColor": DEFAULT_COLOR}

    try:
        renderer = layer.renderer()
        if not renderer:
            return style

        if isinstance(renderer, QgsSingleSymbolRenderer):
            settings = _symbol_settings(renderer.symbol())
            style["simpleColor"] = settings.pop("color")
            style.update(settings)

        elif isinstance(renderer, QgsCategorizedSymbolRenderer):
            style["type"] = "categorized"
            style["propertyId"] = renderer.classAttribute()
            cat_settings: dict = {}
            cat_values: list = []
            fallback_color = DEFAULT_COLOR

            for cat in renderer.categories():
                val = str(cat.value())
                sym = cat.symbol()
                if not val:
                    if sym:
                        fallback_color = sym.color().name()
                    continue
                cat_values.append(val)
                cat_settings[val] = _class_settings(sym)

            style["simpleColor"] = fallback_color
            style["categorizedSettings"] = cat_settings
            style["categorizedValues"] = cat_values

        elif isinstance(renderer, QgsGraduatedSymbolRenderer):
            style["type"] = "graduated"
            style["propertyId"] = renderer.classAttribute()
            classes = []
            for rng in renderer.ranges():
                entry = {"lower": rng.lowerValue(), "upper": rng.upperValue(), **_class_settings(rng.symbol())}
                label = rng.label()
                if isinstance(label, str) and label:
                    entry["label"] = label
                classes.append(entry)
            style["graduatedClasses"] = classes
            source = renderer.sourceSymbol()
            if source:
                style["simpleColor"] = source.color().name()

        else:
            try:
                style["simpleColor"] = renderer.symbol().color().name()
            except Exception as exc:
                _log_ignored("Reading the symbol colour", exc)

    except Exception as exc:
        _log_ignored("Reading the layer's renderer", exc)

    # Layer scale range → zoom range
    try:
        style.update(_zoom_range(layer.hasScaleBasedVisibility(), layer.minimumScale(), layer.maximumScale()))
    except Exception as exc:
        _log_ignored("Reading the layer's scale range", exc)

    # Labels
    try:
        labeling = layer.labeling()
        if labeling and isinstance(labeling, QgsVectorLayerSimpleLabeling):
            settings = labeling.settings()
            if not settings.isExpression and settings.fieldName:
                fmt = settings.format()
                label_settings = {
                    "enabled": True,
                    "propertyId": settings.fieldName,
                    "fontSize": round(_to_px(fmt.size(), fmt.sizeUnit()), 1),
                    "color": fmt.color().name(),
                    "fontFamily": fmt.font().family(),
                    "haloEnabled": fmt.buffer().enabled(),
                    "haloSize": _to_px(fmt.buffer().size(), fmt.buffer().sizeUnit()),
                    "haloColor": fmt.buffer().color().name(),
                }
                placement = _label_placement(layer, settings)
                if placement:
                    label_settings["placement"] = placement
                label_settings.update(_zoom_range(settings.scaleVisibility, settings.minimumScale, settings.maximumScale))
                style["labelSettings"] = label_settings
    except Exception as exc:
        _log_ignored("Reading the labels", exc)

    return style


def geometry_type_str(layer) -> str:
    flat = QgsWkbTypes.flatType(layer.wkbType())
    return {
        QgsWkbTypes.Type.Point: "Point",
        QgsWkbTypes.Type.MultiPoint: "MultiPoint",
        QgsWkbTypes.Type.LineString: "LineString",
        QgsWkbTypes.Type.MultiLineString: "MultiLineString",
        QgsWkbTypes.Type.Polygon: "Polygon",
        QgsWkbTypes.Type.MultiPolygon: "MultiPolygon",
        QgsWkbTypes.Type.GeometryCollection: "GeometryCollection",
        QgsWkbTypes.Type.NoGeometry: "None",
    }.get(flat, "Point")
