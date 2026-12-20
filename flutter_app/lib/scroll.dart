// Scrolling that behaves on Windows: the mouse wheel glides instead of jumping, the scrollbar is tied to its own
// list (so dragging it works and it never fights a second scrollbar), and Page Up, Page Down, Home, End and the
// arrow keys scroll the list you are looking at.
import 'dart:math' as math;

import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

/// A scroll controller whose mouse wheel steps animate. Wheel notches that come quickly add up into one smooth
/// glide; the small, frequent steps of a touchpad move at once, so they stay under your fingers.
class SmoothScrollController extends ScrollController {
  SmoothScrollController({super.initialScrollOffset, super.keepScrollOffset, super.debugLabel});

  static const glide = Duration(milliseconds: 170);

  @override
  ScrollPosition createScrollPosition(ScrollPhysics physics, ScrollContext context, ScrollPosition? oldPosition) =>
      _SmoothPosition(
        physics: physics,
        context: context,
        initialPixels: initialScrollOffset,
        keepScrollOffset: keepScrollOffset,
        oldPosition: oldPosition,
        debugLabel: debugLabel,
      );

  /// Scroll by [delta] pixels with the same glide as the wheel (keyboard scrolling uses this).
  void glideBy(double delta) {
    if (!hasClients) return;
    final p = position;
    if (p is _SmoothPosition) {
      p.glideBy(delta);
    } else {
      p.animateTo((p.pixels + delta).clamp(p.minScrollExtent, p.maxScrollExtent), duration: glide, curve: Curves.easeOutCubic);
    }
  }

  void glideTo(double offset) {
    if (!hasClients) return;
    glideBy(offset - position.pixels);
  }

  /// Glide to the end. A long list builds its last rows only as they come into view, which can make it longer than
  /// it thought; the glide then follows on to the real end.
  void glideToEnd() {
    if (!hasClients) return;
    final p = position;
    if (p is _SmoothPosition) {
      p.glideBy(p.maxScrollExtent - p.pixels, toEnd: 3);
    } else {
      glideTo(p.maxScrollExtent);
    }
  }
}

class _SmoothPosition extends ScrollPositionWithSingleContext {
  _SmoothPosition({
    required super.physics,
    required super.context,
    super.initialPixels,
    super.keepScrollOffset,
    super.oldPosition,
    super.debugLabel,
  });

  double? _target;
  int _run = 0;

  @override
  void pointerScroll(double delta) {
    if (delta == 0.0) return super.pointerScroll(delta);
    // a precision touchpad sends many small steps: follow them directly
    if (delta.abs() < 24 && _target == null) return super.pointerScroll(delta);
    glideBy(delta);
  }

  void glideBy(double delta, {int toEnd = 0}) {
    if (!hasContentDimensions) return;
    final from = _target ?? pixels;
    final to = (from + delta).clamp(minScrollExtent, maxScrollExtent).toDouble();
    if ((to - pixels).abs() < 0.5) {
      _target = null;
      return;
    }
    _target = to;
    final run = ++_run;
    updateUserScrollDirection(delta > 0 ? ScrollDirection.reverse : ScrollDirection.forward);
    animateTo(to, duration: SmoothScrollController.glide, curve: Curves.easeOutCubic).whenComplete(() {
      if (run != _run) return;
      _target = null;
      if (toEnd > 0 && maxScrollExtent - pixels > 0.5) glideBy(maxScrollExtent - pixels, toEnd: toEnd - 1);
    });
  }

  @override
  void beginActivity(ScrollActivity? newActivity) {
    // a drag or a fling ends any glide in progress, and the next wheel step starts from where the list is
    if (newActivity is! DrivenScrollActivity) _target = null;
    super.beginActivity(newActivity);
  }

  @override
  void applyNewDimensions() {
    super.applyNewDimensions();
    final t = _target;
    if (t != null && (t > maxScrollExtent || t < minScrollExtent)) _target = t.clamp(minScrollExtent, maxScrollExtent).toDouble();
  }
}

/// A scrolling area: builds its child with a [SmoothScrollController], shows a scrollbar tied to it that can be
/// dragged, and makes it the target of the keyboard while the mouse is over it (or, if the mouse is over no list,
/// the biggest list of the section on screen).
class ScrollArea extends StatefulWidget {
  const ScrollArea({super.key, required this.builder, this.thumbAlways = true, this.keyboard = true});

  final Widget Function(BuildContext context, ScrollController controller) builder;

  /// Show the scrollbar thumb all the time (otherwise only while scrolling or when the mouse is near).
  final bool thumbAlways;

  /// Whether Page Up, Page Down, Home, End and the arrows may scroll this area.
  final bool keyboard;

  @override
  State<ScrollArea> createState() => ScrollAreaState();
}

class ScrollAreaState extends State<ScrollArea> {
  static final List<ScrollAreaState> _all = [];
  static ScrollAreaState? _hovered;

  final controller = SmoothScrollController();

  @override
  void initState() {
    super.initState();
    if (widget.keyboard) _all.add(this);
  }

  @override
  void dispose() {
    _all.remove(this);
    if (identical(_hovered, this)) _hovered = null;
    controller.dispose();
    super.dispose();
  }

  bool get _onScreen {
    if (!mounted || !controller.hasClients) return false;
    if (!TickerMode.valuesOf(context).enabled) return false;
    final ro = context.findRenderObject();
    return ro is RenderBox && ro.attached && ro.hasSize;
  }

  double get _viewport => controller.hasClients && controller.position.hasViewportDimension ? controller.position.viewportDimension : 0;

  /// The area the keyboard scrolls: the one under the mouse, else the biggest one in the section on screen.
  static ScrollAreaState? target() {
    final h = _hovered;
    if (h != null && h._onScreen && h.controller.position.maxScrollExtent > 0) return h;
    ScrollAreaState? best;
    for (final a in _all) {
      if (!a._onScreen || a.controller.position.maxScrollExtent <= 0) continue;
      if (best == null || a._viewport > best._viewport) best = a;
    }
    return best;
  }

  /// Scroll the target area for a key; returns whether a key was used.
  static bool handleKey(LogicalKeyboardKey key) {
    final a = target();
    if (a == null) return false;
    final c = a.controller;
    final p = c.position;
    final page = math.max(80.0, p.viewportDimension * 0.85);
    if (key == LogicalKeyboardKey.pageDown || key == LogicalKeyboardKey.space) {
      c.glideBy(page);
    } else if (key == LogicalKeyboardKey.pageUp) {
      c.glideBy(-page);
    } else if (key == LogicalKeyboardKey.arrowDown) {
      c.glideBy(64);
    } else if (key == LogicalKeyboardKey.arrowUp) {
      c.glideBy(-64);
    } else if (key == LogicalKeyboardKey.home) {
      c.glideTo(p.minScrollExtent);
    } else if (key == LogicalKeyboardKey.end) {
      c.glideToEnd();
    } else {
      return false;
    }
    return true;
  }

  @override
  Widget build(BuildContext context) {
    // the inner list draws no scrollbar of its own (the default on desktop), so there is exactly one, tied to it
    final behavior = ScrollConfiguration.of(context).copyWith(scrollbars: false);
    return MouseRegion(
      onEnter: (_) => _hovered = this,
      onHover: (_) => _hovered = this,
      onExit: (_) {
        if (identical(_hovered, this)) _hovered = null;
      },
      child: Scrollbar(
        controller: controller,
        thumbVisibility: widget.thumbAlways,
        interactive: true,
        child: ScrollConfiguration(behavior: behavior, child: widget.builder(context, controller)),
      ),
    );
  }
}

/// Keys that scroll, for the app's top-level shortcuts. They are only used when no text field or list has
/// taken them first.
const scrollKeys = [
  LogicalKeyboardKey.pageDown,
  LogicalKeyboardKey.pageUp,
  LogicalKeyboardKey.home,
  LogicalKeyboardKey.end,
  LogicalKeyboardKey.arrowDown,
  LogicalKeyboardKey.arrowUp,
];
