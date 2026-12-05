"""Pictures drawn with plain Canvas shapes (no image files, no emoji fonts: those render badly on old
Windows Tk). draw(canvas, name, size) paints a size x size icon at the canvas origin."""

FG, ACCENT, WARN, OK = "#333333", "#2b6cb0", "#c05621", "#2f855a"


def draw(c, name, s=64):
    f = getattr(_Icons, name, None) or _Icons.warn
    f(c, s)


def _arrow_down(c, s, x, y0, y1, col, w=None):
    w = w or s * 0.14
    c.create_line(x, y0, x, y1, width=w, fill=col, capstyle="round")
    c.create_polygon(x - s * .2, y1 - s * .18, x + s * .2, y1 - s * .18, x, y1 + s * .06, fill=col, outline=col)


class _Icons(object):
    @staticmethod
    def download(c, s):                       # arrow into a tray
        _arrow_down(c, s, s / 2, s * .08, s * .55, ACCENT)
        c.create_line(s * .15, s * .65, s * .15, s * .88, s * .85, s * .88, s * .85, s * .65,
                      width=s * .08, fill=ACCENT, joinstyle="round")

    @staticmethod
    def usb(c, s):                            # folder with an arrow going in
        c.create_polygon(s * .08, s * .3, s * .38, s * .3, s * .46, s * .4, s * .92, s * .4, s * .92, s * .85,
                         s * .08, s * .85, fill="#ecc94b", outline=FG, width=2)
        _arrow_down(c, s, s * .5, s * .45, s * .78, ACCENT, s * .09)

    @staticmethod
    def share(c, s):                          # two drives with an arrow between
        for x in (.05, .65):
            c.create_rectangle(s * x, s * .3, s * (x + .3), s * .8, fill="#e2e8f0", outline=FG, width=2)
            c.create_oval(s * (x + .1), s * .65, s * (x + .2), s * .72, fill=FG, outline=FG)
        c.create_line(s * .4, s * .55, s * .6, s * .55, width=s * .08, fill=ACCENT, arrow="last")

    @staticmethod
    def library(c, s):                        # three books
        for i, col in enumerate(("#c05621", "#2b6cb0", "#2f855a")):
            c.create_rectangle(s * (.12 + i * .26), s * .2, s * (.32 + i * .26), s * .85, fill=col, outline=FG)

    @staticmethod
    def warn(c, s):
        c.create_polygon(s / 2, s * .08, s * .95, s * .9, s * .05, s * .9, fill="#ecc94b", outline=FG, width=2)
        c.create_line(s / 2, s * .35, s / 2, s * .65, width=s * .09, fill=FG)
        c.create_oval(s * .46, s * .73, s * .54, s * .81, fill=FG, outline=FG)

    @staticmethod
    def ok(c, s):
        c.create_oval(s * .05, s * .05, s * .95, s * .95, fill=OK, outline=OK)
        c.create_line(s * .27, s * .52, s * .44, s * .7, s * .75, s * .32, width=s * .1, fill="white",
                      capstyle="round", joinstyle="round")

    @staticmethod
    def nospace(c, s):                        # full bar
        c.create_rectangle(s * .08, s * .35, s * .92, s * .65, fill="#e2e8f0", outline=FG, width=2)
        c.create_rectangle(s * .08, s * .35, s * .92, s * .65, fill=WARN, outline=FG, width=2)
        c.create_line(s * .2, s * .8, s * .8, s * .8, width=s * .05, fill=FG)

    @staticmethod
    def lock(c, s):
        c.create_arc(s * .27, s * .1, s * .73, s * .6, start=0, extent=180, style="arc", width=s * .08, outline=FG)
        c.create_rectangle(s * .2, s * .42, s * .8, s * .9, fill="#ecc94b", outline=FG, width=2)
        c.create_line(s * .3, s * .85, s * .7, s * .47, width=s * .07, fill="#c53030")

    @staticmethod
    def clock(c, s):
        c.create_oval(s * .08, s * .08, s * .92, s * .92, fill="white", outline=FG, width=3)
        c.create_line(s / 2, s / 2, s / 2, s * .22, width=s * .06, fill=FG)
        c.create_line(s / 2, s / 2, s * .7, s * .6, width=s * .06, fill=FG)

    @staticmethod
    def old(c, s):
        _Icons.clock(c, s)

    @staticmethod
    def newer(c, s):
        c.create_polygon(s / 2, s * .08, s * .9, s * .55, s * .62, s * .55, s * .62, s * .9, s * .38, s * .9,
                         s * .38, s * .55, s * .1, s * .55, fill=ACCENT, outline=FG)

    @staticmethod
    def pack_broken(c, s):
        c.create_rectangle(s * .15, s * .25, s * .85, s * .85, fill="#e2e8f0", outline=FG, width=2)
        c.create_line(s * .45, s * .25, s * .55, s * .45, s * .4, s * .6, s * .55, s * .85, width=s * .05, fill="#c53030")

    @staticmethod
    def stop(c, s):
        c.create_oval(s * .08, s * .08, s * .92, s * .92, fill="#c53030", outline=FG, width=2)
        c.create_rectangle(s * .25, s * .43, s * .75, s * .57, fill="white", outline="white")

    @staticmethod
    def whole_set(c, s):
        for dx in (0, .12, .24):
            c.create_rectangle(s * (.08 + dx), s * (.2 + dx), s * (.6 + dx), s * (.6 + dx), fill="#e2e8f0", outline=FG)

    @staticmethod
    def offline(c, s):
        c.create_oval(s * .1, s * .25, s * .9, s * .75, fill="#e2e8f0", outline=FG, width=2)
        c.create_line(s * .1, s * .9, s * .9, s * .1, width=s * .08, fill="#c53030")

    @staticmethod
    def unplugged(c, s):
        c.create_rectangle(s * .3, s * .4, s * .7, s * .9, fill="#e2e8f0", outline=FG, width=2)
        c.create_rectangle(s * .38, s * .12, s * .62, s * .4, fill=FG, outline=FG)
        c.create_line(s * .1, s * .9, s * .9, s * .1, width=s * .07, fill="#c53030")

    @staticmethod
    def lock_drive(c, s):
        _Icons.lock(c, s)
