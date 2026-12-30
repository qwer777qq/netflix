"""Procedural three-panel shot. All surfaces originate from projected vertices."""
import math

from PIL import Image, ImageDraw, ImageFilter


def ease(t):
    t = max(0., min(1., t))
    return t*t*(3-2*t)


def mix(a, b, t):
    return tuple(round(x+(y-x)*t) for x,y in zip(a,b))


def geometry(v):
    """Stage growth, a staggered two-leaf hinge and a quiet landing.

    v is normalized cumulative visual activity, not seconds. The leaves meet
    the central panel at rest and only slide apart once they face the viewer.
    """
    # Activity is measured in pixels. Growing area and an edge-on hinge
    # are nonlinear in apparent length. Avoid easing these cues twice.
    scale = .09+.91*math.sqrt(min(1., max(0., v/.148)))
    left = ease(math.sqrt(max(0., (v-.154)/.52)))
    right = ease(max(0., (v-.305)/.45)**.65)
    space = 86*ease((v-.71)/.28)
    w, h = 296*scale, 388*scale
    def leaf(side, turn):
        theta = turn*math.pi
        x0 = side*(w/2+space)
        x1 = x0-side*w*math.cos(theta)
        z = w*math.sin(theta)
        return [(x0,-h/2,0),(x1,-h/2,z),(x1,h/2,z),(x0,h/2,0)]
    center = [(-w/2,-h/2,0),(w/2,-h/2,0),(w/2,h/2,0),(-w/2,h/2,0)]
    return [(center,1.), (leaf(1,right),right), (leaf(-1,left),left)]


def frame(v, width):
    """Project each rigid panel. Color only its reverse face blue."""
    w = width*2 if width <= 1920 else width
    h = w*9//16
    scale = w/1920
    def point(vertex):
        x,y,z = vertex
        mag = 1600/(1600-z)
        return (round(w/2+x*mag*scale),round(h/2+y*mag*scale))
    scene = Image.new("RGB", (w,h), "white")
    objects = geometry(v)
    mask = Image.new("L", (480,270), 0)
    shadows = ImageDraw.Draw(mask)
    for points,turn in objects:
        shadow = [(round(240+(x+12+z*.26)/4),round(135+(y+15+z*.35)/4))
                  for x,y,z in points]
        shadows.polygon(shadow, fill=52)
    softness = 2.6+4*max(p[2] for corners,_ in objects for p in corners)/296
    mask = mask.filter(ImageFilter.GaussianBlur(softness))
    scene.paste((11,33,77),(0,0,w,h),mask.resize((w,h),Image.Resampling.BILINEAR))
    d = ImageDraw.Draw(scene)
    for i,(corners,turn) in enumerate(objects):
        poly = [point(p) for p in corners]
        if abs(poly[0][0]-poly[1][0]) < 2:
            continue
        tint = math.sin(math.pi*turn)
        paper = mix((255,255,255),(196,208,234),tint*tint)
        if i == 1:
            paper = mix((17,67,192),paper,ease((turn-.40)/.14))
        if i == 0:
            paper = mix((31,79,220),paper,ease((v-.44)/.31))
        d.polygon(poly,fill=paper)
        d.line(poly+[poly[0]],fill=(23,34,52),width=max(1,round(scale*5)),joint="curve")
        inset = [(round(x*.934+sum(q[0] for q in poly)*.0165),
                  round(y*.947+sum(q[1] for q in poly)*.01325)) for x,y in poly]
        d.line(inset+[inset[0]],fill=(30,89,204),width=max(1,round(scale*2)),joint="curve")
    if w != width:
        return scene.resize((width,width*9//16),Image.Resampling.LANCZOS)
    return scene
