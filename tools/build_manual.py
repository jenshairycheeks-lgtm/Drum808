#!/usr/bin/env python3
"""Builds the T5 Sequencer + Drum808 user manual (A4 PDF)."""
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, PageTemplate, Frame, Paragraph, Spacer, Table,
                                TableStyle, PageBreak, KeepTogether, NextPageTemplate, Flowable)
from reportlab.platypus.tableofcontents import TableOfContents

F = "/usr/share/fonts/truetype/dejavu/"
pdfmetrics.registerFont(TTFont("Sans", F + "DejaVuSans.ttf"))
pdfmetrics.registerFont(TTFont("Sans-Bold", F + "DejaVuSans-Bold.ttf"))
pdfmetrics.registerFont(TTFont("Sans-Oblique", F + "DejaVuSans-Oblique.ttf"))
pdfmetrics.registerFont(TTFont("Sans-BoldOblique", F + "DejaVuSans-BoldOblique.ttf"))
from reportlab.pdfbase.pdfmetrics import registerFontFamily
registerFontFamily("Sans", normal="Sans", bold="Sans-Bold", italic="Sans-Oblique", boldItalic="Sans-BoldOblique")

ORANGE = colors.HexColor("#E8531F")
INK = colors.HexColor("#1E1E24")
GREY = colors.HexColor("#5E5E68")
LIGHT = colors.HexColor("#F3F1EE")
LINE = colors.HexColor("#D8D4CE")
BLUE = colors.HexColor("#2C6E9E")

base = dict(fontName="Sans", fontSize=11, leading=15.5, textColor=INK)
S = {
    "body": ParagraphStyle("body", **base, spaceAfter=7),
    "h1": ParagraphStyle("h1", fontName="Sans-Bold", fontSize=21, leading=26, textColor=ORANGE, spaceBefore=4, spaceAfter=12, keepWithNext=1),
    "h2": ParagraphStyle("h2", fontName="Sans-Bold", fontSize=14.5, leading=19, textColor=INK, spaceBefore=12, spaceAfter=6, keepWithNext=1),
    "h3": ParagraphStyle("h3", fontName="Sans-Bold", fontSize=12, leading=16, textColor=BLUE, spaceBefore=8, spaceAfter=4, keepWithNext=1),
    "bullet": ParagraphStyle("bullet", **base, leftIndent=14, bulletIndent=3, spaceAfter=3.5),
    "num": ParagraphStyle("num", **base, leftIndent=18, bulletIndent=2, spaceAfter=3.5),
    "cell": ParagraphStyle("cell", fontName="Sans", fontSize=10, leading=13.5, textColor=INK),
    "cellb": ParagraphStyle("cellb", fontName="Sans-Bold", fontSize=10, leading=13.5, textColor=INK),
    "cellh": ParagraphStyle("cellh", fontName="Sans-Bold", fontSize=10, leading=13.5, textColor=colors.white),
    "note": ParagraphStyle("note", fontName="Sans", fontSize=10.5, leading=14.5, textColor=INK),
    "mono": ParagraphStyle("mono", fontName="Sans", fontSize=10, leading=14, textColor=INK, leftIndent=8),
    "toc1": ParagraphStyle("toc1", fontName="Sans-Bold", fontSize=11, leading=13.5, spaceBefore=3, leftIndent=0),
    "toc2": ParagraphStyle("toc2", fontName="Sans", fontSize=9.5, leading=11.1, leftIndent=16, textColor=GREY),
    "h1c": ParagraphStyle("h1c", fontName="Sans-Bold", fontSize=21, leading=26, textColor=ORANGE, spaceBefore=4, spaceAfter=8),
}

story = []
def P(t, st="body"): story.append(Paragraph(t, S[st]))
def H1(t): story.append(Paragraph(t, S["h1"]))
def H2(t): story.append(Paragraph(t, S["h2"]))
def H3(t): story.append(Paragraph(t, S["h3"]))
def bullets(items):
    for i in items: story.append(Paragraph(i, S["bullet"], bulletText="•"))
    story.append(Spacer(1, 4))
def steps(items):
    for n, i in enumerate(items, 1): story.append(Paragraph(i, S["num"], bulletText="%d." % n))
    story.append(Spacer(1, 4))
def table(rows, widths, head=True):
    data = []
    for r, row in enumerate(rows):
        st = S["cellh"] if (head and r == 0) else S["cell"]
        data.append([Paragraph(c, S["cellb"] if (c_i == 0 and not (head and r == 0)) else st)
                     for c_i, c in enumerate(row)])
    t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1 if head else 0)
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("GRID", (0, 0), (-1, -1), 0.5, LINE),
             ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
             ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]
    if head:
        style += [("BACKGROUND", (0, 0), (-1, 0), INK)]
        for r in range(1, len(rows)):
            if r % 2 == 0: style.append(("BACKGROUND", (0, r), (-1, r), LIGHT))
    t.setStyle(TableStyle(style))
    story.append(t)
    story.append(Spacer(1, 8))
def note(t, title="Note"):
    tb = Table([[Paragraph("<b>%s</b>  %s" % (title, t), S["note"])]], colWidths=[170 * mm])
    tb.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), LIGHT),
                            ("LINEBEFORE", (0, 0), (0, -1), 3, ORANGE),
                            ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                            ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    story.append(KeepTogether([tb, Spacer(1, 9)]))

class Diagram(Flowable):
    """Simple wiring diagram."""
    def __init__(self, boxes, links, h):
        super().__init__(); self.boxes, self.links, self.h = boxes, links, h
    def wrap(self, w, h): return (170 * mm, self.h * mm)
    def draw(self):
        c = self.canv
        pos = {}
        for key, (x, y, w, h, label, sub, fill) in self.boxes.items():
            c.setFillColor(fill); c.setStrokeColor(INK); c.setLineWidth(0.8)
            c.roundRect(x * mm, y * mm, w * mm, h * mm, 3 * mm, fill=1, stroke=1)
            c.setFillColor(INK if fill != INK else colors.white)
            c.setFont("Sans-Bold", 10.5); c.drawCentredString((x + w / 2) * mm, (y + h / 2 + 1.2) * mm, label)
            c.setFont("Sans", 8.5); c.drawCentredString((x + w / 2) * mm, (y + h / 2 - 3.6) * mm, sub)
            pos[key] = (x, y, w, h)
        c.setStrokeColor(GREY); c.setLineWidth(1.2)
        for a, b, label in self.links:
            ax, ay, aw, ah = pos[a]; bx, by, bw, bh = pos[b]
            x1, y1 = (ax + aw) * mm, (ay + ah / 2) * mm
            x2, y2 = bx * mm, (by + bh / 2) * mm
            mx = (x1 + x2) / 2
            p = c.beginPath(); p.moveTo(x1, y1); p.lineTo(mx, y1); p.lineTo(mx, y2); p.lineTo(x2, y2)
            c.drawPath(p, stroke=1, fill=0)
            if label:
                c.setFont("Sans", 8); c.setFillColor(GREY)
                c.drawString(x1 + 1.5 * mm, y1 + 1.5 * mm, label)

# ---------------------------------------------------------------- page templates
def cover(c, doc):
    w, h = A4
    c.setFillColor(INK); c.rect(0, 0, w, h, fill=1, stroke=0)
    c.setFillColor(ORANGE); c.rect(0, h - 95 * mm, w, 6 * mm, fill=1, stroke=0)
    # step grid motif
    for r in range(4):
        for s in range(16):
            on = (r == 0 and s % 4 == 0) or (r == 1 and s in (4, 12)) or (r == 2 and s % 2 == 0) or (r == 3 and s in (3, 7, 10, 14))
            c.setFillColor(ORANGE if on else colors.HexColor("#33333C"))
            c.roundRect((20 + s * 10.6) * mm, (h / mm - 175 - r * 10.6) * mm, 8.6 * mm, 8.6 * mm, 1.2 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Sans-Bold", 34); c.drawString(20 * mm, h - 60 * mm, "T5 Sequencer")
    c.setFont("Sans-Bold", 34); c.drawString(20 * mm, h - 75 * mm, "& Drum808")
    c.setFont("Sans", 15); c.setFillColor(colors.HexColor("#C9C6C0"))
    c.drawString(20 * mm, h - 115 * mm, "User manual")
    c.setFont("Sans", 11)
    c.drawString(20 * mm, h - 124 * mm, "LilyGO T5 e-paper sequencer  ·  Anbernic RG35XX drum machine and MIDI hub")
    c.setFont("Sans", 9.5); c.setFillColor(colors.HexColor("#8E8B86"))
    c.drawString(20 * mm, 20 * mm, "December 2026 · second edition: track volume and mixer")

def later(c, doc):
    w, h = A4
    c.setStrokeColor(LINE); c.setLineWidth(0.6); c.line(20 * mm, 16 * mm, w - 20 * mm, 16 * mm)
    c.setFont("Sans", 8.5); c.setFillColor(GREY)
    c.drawString(20 * mm, 11 * mm, "T5 Sequencer & Drum808 — User manual")
    c.drawRightString(w - 20 * mm, 11 * mm, str(doc.page))

class Doc(BaseDocTemplate):
    def __init__(self, fn):
        super().__init__(fn, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=22 * mm,
                         title="T5 Sequencer & Drum808 — User manual", author="Drum808")
        fr = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="f")
        self.addPageTemplates([PageTemplate("cover", [fr], onPage=cover), PageTemplate("normal", [fr], onPage=later)])
    def afterFlowable(self, fl):
        if isinstance(fl, Paragraph) and fl.style.name in ("h1", "h2"):
            lvl = 0 if fl.style.name == "h1" else 1
            text = fl.getPlainText()
            key = "k%d" % id(fl)
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(text, key, level=lvl)
            self.notify("TOCEntry", (lvl, text, self.page, key))

# ================================================================ CONTENT
story.append(NextPageTemplate("normal")); story.append(PageBreak())

story.append(Paragraph("Contents", S["h1c"]))
toc = TableOfContents(); toc.levelStyles = [S["toc1"], S["toc2"]]; story.append(toc)
story.append(PageBreak())

# ---------------------------------------------------------------- 1
H1("1  Your setup")
P("This manual covers two instruments that work together:")
bullets(["<b>T5 Sequencer</b>: an 8-track, 16-step MIDI sequencer on the LilyGO T5 4.7\" e-paper board. It plays your "
         "M-VAVE FM-1 and any other USB MIDI gear, records what you play, and keeps songs on its SD card.",
         "<b>Drum808</b>: an app for the Anbernic RG35XX (running muOS). It is an 808-style drum machine with its own "
         "patterns and song chains, a USB MIDI hub that connects the T5 and the FM-1, and a web page for editing from a phone or PC."])
H2("Connecting everything")
P("Both the T5 and the FM-1 are USB MIDI <i>devices</i>, so something has to act as the USB <i>host</i> between them. "
  "You have two choices.")
H3("Option A: the RG35XX as the hub (recommended)")
story.append(Diagram({
    "rg": (0, 12, 42, 18, "RG35XX", "Drum808 (USB host)", colors.HexColor("#FCE3D8")),
    "hub": (66, 12, 38, 18, "Powered hub", "D-Link DUB-H7", LIGHT),
    "t5": (122, 24, 46, 14, "T5 Sequencer", "controller", colors.HexColor("#DDEBF5")),
    "fm": (122, 2, 46, 14, "M-VAVE FM-1", "synth", colors.HexColor("#DDEBF5")),
}, [("rg", "hub", "USB-C OTG"), ("hub", "t5", ""), ("hub", "fm", "")], 42))
story.append(Spacer(1, 6))
bullets(["The hub must be a <b>powered</b> hub. The RG35XX's port can't power the T5 and the FM-1 on its own.",
         "Drum808 passes MIDI between the T5 and the FM-1, plays drums on channel 10, and follows the T5's clock.",
         "MIDI only flows while Drum808 is open on the RG35XX."])
H3("Option B: the CME H2MIDI Pro as the hub")
P("Plug the T5 and the FM-1 into a USB 2.0 hub connected to the H2MIDI Pro's USB-A port, and power the H2MIDI from its "
  "USB-C port. In HxMIDI Tools, route T5 → FM-1 and FM-1 → T5 (never a device back to itself). "
  "Some USB 3 hubs don't work with the H2MIDI; a simple USB 2.0 hub does. Use this when the RG35XX isn't part of the setup.")
H2("MIDI channels")
table([["Channel", "Used for"],
       ["10", "Drums (General MIDI drum map). Drum808 plays these; the T5's DRUMS track sends on 10."],
       ["1–4", "The FM-1's four parts (T5 tracks PART 1–4 by default)."],
       ["5–7", "Spare melodic tracks on the T5 (TRACK 6–8)."]], [28, 142])
H2("Web pages at a glance")
table([["Device", "Address", "Shown where"],
       ["T5", "http://t5seq.local on your home Wi-Fi, or the address on its WIFI page", "FILES → WIFI on the T5"],
       ["RG35XX (Drum808)", "http://&lt;RG35XX address&gt;:8080, then the PIN", "Top right of the Drum808 pattern screen, in blue"]],
      [34, 76, 60])
story.append(PageBreak())

# ---------------------------------------------------------------- 2 T5
H1("2  T5 Sequencer")
P("The T5 holds one <b>song</b> at a time: <b>8 tracks</b>, each with <b>8 clips</b>. A clip is one bar of 16 steps. "
  "Each track plays one of its clips at a time, and a <b>scene</b> is a column of clips played together. "
  "Your work is saved to the T5's own memory a few seconds after each change, and when you power off. Songs can also be saved to the SD card.")
H2("Buttons on the board")
table([["Control", "What it does"],
       ["BOOT, press", "Play / stop."],
       ["BOOT, hold 1.5 s", "Power off (shows an off screen). Press BOOT to wake."],
       ["RST", "Restarts the T5. Hold BOOT, tap RST, release BOOT to enter download mode for flashing."]], [42, 128])
H2("Top bar")
P("The top bar is on every screen.")
table([["Button", "What it does"],
       ["PLAY / STOP", "Start or stop. Sends MIDI Start / Stop. MIDI clock runs all the time so other gear (Drum808) stays in sync."],
       ["REC", "Record into armed tracks. From stopped, playback starts with a one-bar count-in."],
       ["−  /  +", "Tempo down / up by 5 BPM (40–300)."],
       ["CLIPS / EDIT / BACK", "Switches between the EDIT and CLIPS screens; BACK leaves an editor."],
       ["CLEAR", "EDIT screen: clears every track's playing clip. In an editor: clears that clip."],
       ["FILES", "On the CLIPS screen: opens the SD card screen."],
       ["WIFI", "On the FILES screen: opens the Wi-Fi page (tap again to go back)."]], [42, 128])
P("The status line shows the USB state (<b>USB OK</b>, <b>NO HOST</b> or <b>NO USB</b>) and the last note received, e.g. "
  "<b>IN C4 CH1</b>, which helps check your routing. <b>NO HOST</b> means nothing is reading the T5's MIDI yet: "
  "connect it to the hub, the H2MIDI Pro or a computer.")
H2("EDIT screen")
P("Shows the 16 steps of each track's playing clip.")
table([["Action", "Result"],
       ["Tap a track's steps", "Opens that clip: the <b>drum editor</b> for a drum track, the <b>piano roll</b> for a melodic track."],
       ["Tap a track name", "Mute / unmute the track."],
       ["Hold a track name", "Opens the track's settings (see below)."]], [42, 128])
H2("Drum editor")
P("A drum track holds a <b>kit of 8 sounds</b>, shown as 8 rows × 16 steps.")
bullets(["Tap a step to add or remove a hit.",
         "Tap a drum name to choose that row and hear it.",
         "<b>SOUND−</b> / <b>SOUND+</b> change the chosen row's sound (General MIDI note). Its hits move with it, and two rows can never share a sound.",
         "<b>BACK</b> returns to EDIT."])
H2("Piano roll")
bullets(["Tap an empty cell to add a note of the current length; tap a note to delete it.",
         "<b>LEN</b> cycles the new-note length: 1, 2, 4, 8 or 16 steps.",
         "<b>OCT−</b> / <b>OCT+</b> scroll down / up an octave. Tap a note name to hear it.",
         "<b>BACK</b> returns to EDIT."])
H2("Track settings (hold a track name)")
table([["Setting", "Meaning"],
       ["DRUM / MELODY", "The track type. Switching to drums adds the track's notes to its kit."],
       ["Channel − / +", "The MIDI channel the track sends on (1–16)."],
       ["Input − / +", "Recording: which incoming channel this track records (ANY, or 1–16). Lets two keyboards record onto different tracks."],
       ["Note / Octave", "Melodic tracks: where the piano roll starts, and the preview note."],
       ["Volume − / +", "The track's level, 0–127 in steps of 5 (100 is normal). Sent to the synth as MIDI volume (CC 7) on the track's channel straight away, at every PLAY and after a song loads. Tracks sharing a channel share its volume. The DRUMS track's volume sets Drum808's overall drum level."],
       ["TEST", "Plays the track's sound once."],
       ["ARM REC", "Arms the track for recording (shows ARMED). Arming isn't saved."],
       ["SEND SOUND", "Sends the track's remembered FM-1 sound (see SysEx)."],
       ["DONE", "Closes the settings."]], [42, 128])
H2("CLIPS screen")
table([["Action", "Result"],
       ["Tap a clip", "Plays it from the next bar. Tap the playing clip to stop its track; tap a waiting clip to cancel."],
       ["Hold a clip", "Switches to it now and opens it in EDIT."],
       ["S1–S8", "Launches a scene: every track plays that column's clip from the next bar (tracks with an empty clip stop)."],
       ["Tap a track name", "Mute / unmute."]], [42, 128])
H2("Recording")
steps(["Hold the track's name, tap <b>ARM REC</b> and set its <b>Input</b> channel if needed, then <b>DONE</b>.",
       "Tap <b>REC</b>. From stopped you get one bar of count-in, then recording starts.",
       "Play your keyboard or the FM-1. Notes are snapped to the nearest step and added to the playing clip of every armed track listening on that channel.",
       "Tap <b>REC</b> again to stop recording."])
H2("FILES: songs on the SD card")
table([["Button", "What it does"],
       ["SAVE NEW", "Saves the current song as the next free SONG01, SONG02…"],
       ["SAVE OVER", "Overwrites the song selected in the list."],
       ["LOAD", "Loads the selected song (stops playback first)."],
       ["EXPORT MIDI", "Writes one MIDI file per scene, plus a settings file, to /export."],
       ["RESET ALL", "Tap twice: back to factory tracks with every clip empty. Songs on the SD card are kept."],
       ["SYSEX &gt;", "Switches the list to the SysEx library."],
       ["PREV / NEXT", "Pages through a long list."]], [42, 128])
P("Card layout: <b>/songs</b> holds songs (.t5s), <b>/export</b> holds MIDI exports and <b>/sysex</b> holds FM-1 patches.")
H2("FILES: SysEx library (FM-1 sounds)")
table([["Button", "What it does"],
       ["SEND", "Sends the selected .syx file. A 32-voice DX7 bank opens as a grid of its voices: tap a voice to send just that one (it lands on the voice selected on the FM-1 and lasts until the FM-1 is switched off). SEND ALL sends the whole bank."],
       ["RECEIVE", "Listens for SysEx (export a bank from the FM-1), then STOP RX saves it as RXnn.syx."],
       ["FOR: …", "Chooses a track to remember what you send as its sound."],
       ["SEND SOUNDS", "Steps through every track that has a remembered sound, telling you which FM-1 voice to select first."],
       ["&lt; SONGS", "Back to the song list."]], [42, 128])
note("On FM-1 firmware V16, saving a bank on the FM-1 itself fails, so single voices sent from the T5 are the way to "
     "load sounds until M-VAVE fixes it.", "FM-1")
H2("WIFI page")
table([["Button", "What it does"],
       ["WIFI ON", "Switches Wi-Fi on or off (remembered). It tries your home network for 10 s, then falls back to its own network, T5-SEQ."],
       ["NEW PASSWORD", "Tap twice: makes a new random password for T5-SEQ (joined devices disconnect)."],
       ["FORGET HOME", "Tap twice: forgets the saved home network."]], [42, 128])
P("The page shows the network, the password for T5-SEQ and the address to type. Choose your home network at "
  "<b>Wi-Fi setup</b> on the T5's web page.")
H2("The T5's web page")
table([["Tab", "What it's for"],
       ["Steps", "The 8 tracks' playing clips. Click a track's steps to open the drum editor or the piano roll (drag notes to move or resize; right-click or double-click to delete). Click a name to mute; the gear opens track settings, including the Volume slider."],
       ["Clips", "The clip launcher: click to queue, double-click to switch now and edit, scenes play whole columns."],
       ["SysEx", "Upload .syx files, open banks and send voices, choose which track remembers a sound."],
       ["Songs", "Upload .t5s songs, load a song, download a copy. Drum808 can send songs here directly."]], [28, 142])
note("Track volume, the <b>Songs</b> tab and receiving songs from Drum808 need the updated T5 firmware (December 2026). "
     "Build and flash it from the t5 sequencer folder with <b>python -m platformio run -t upload</b>.", "Firmware")
story.append(Spacer(1, 10))

# ---------------------------------------------------------------- 3 Drum808
H1("3  Drum808 on the RG35XX")
P("Drum808 is an app for muOS. Open it from <b>Applications → Drum808</b>. It needs no computer: patterns, songs, "
  "routing and sounds are all stored on the RG35XX's SD card.")
H2("First start: button setup")
P("The first time it runs, Drum808 asks you to press each button in turn: the D-pad, A, B, X, Y, L1, R1, L2, R2, "
  "Select, Start and Menu. Anything you don't assign, including the volume buttons, is ignored. "
  "To redo the setup, delete <b>buttons.json</b> from the app's folder.")
H2("Leaving the app")
P("Press <b>Menu</b>, or <b>hold Start for 2 seconds</b>, or press <b>Select+Start</b>. Always leave the app before "
  "switching off, and always shut muOS down before taking out the SD card.")
H2("Pattern screen")
P("The main screen shows 12 drums × 16 steps for the current pattern. The top line shows the pattern (or song position), "
  "tempo, <b>EXT</b> when following the T5's clock or <b>INT</b> when using its own, and PLAY / STOP. The second line lists "
  "connected USB MIDI devices (the controller is marked &gt;) and the web address and PIN.")
table([["Control", "Action"],
       ["D-pad", "Move the cursor."],
       ["A", "Step on / off."],
       ["X", "Accent the step (louder, shown with a white dot)."],
       ["B", "Hear the current row's sound."],
       ["L1 / R1", "Previous / next pattern (16 in total). While playing, the change happens at the next bar."],
       ["L2 / R2", "Tempo −1 / +1 (hold Select for ±10). Only when there is no T5 clock."],
       ["Start", "Play / stop when there's no T5 clock. With the T5 connected, the T5 controls play and stop."],
       ["Y", "Copy the pattern."],
       ["Select+Y", "Paste into the current pattern."],
       ["Select+X", "Clear the pattern."],
       ["Select+R1", "Song mode on / off."],
       ["Select+B", "Open the Song page."],
       ["Select+A", "Open the Routing page."],
       ["Select+L1", "Open the Mixer page."],
       ["Menu, or hold Start", "Exit."]], [42, 128])
H3("The 12 drums")
table([["Row", "Note", "Row", "Note", "Row", "Note"],
       ["Kick", "36", "Closed hat", "42", "Hi tom", "48"],
       ["Snare", "38", "Open hat", "46", "Cymbal", "49"],
       ["Clap", "39", "Low tom", "41", "Cowbell", "56"],
       ["Rim", "37", "Mid tom", "45", "Claves", "75"]], [30, 26, 30, 26, 30, 28])
P("Other General MIDI drum notes play the nearest sound (e.g. 35 plays the kick, 44 the pedal hat, 51 the cymbal). "
  "Closed and pedal hats cut off a ringing open hat, as on a real 808. Velocity sets how loud each hit is.")
H2("Timing: following the T5")
bullets(["When the T5 sends MIDI clock, Drum808 follows its tempo, start and stop (shown as <b>EXT</b>). Patterns start at the beginning of the bar when you press PLAY on the T5.",
         "Without a clock, Drum808 uses its own tempo (<b>INT</b>) and Start plays and stops.",
         "Channel 10 notes from the T5 play as well, so you can layer the T5's drum track on top. Mute the T5's DRUMS track if you only want Drum808's patterns."])
H2("Song page (Select+B)")
P("A song is a <b>chain</b>: a list of patterns, each with a number of repeats. In <b>song mode</b> the chain plays bar by bar and loops at the end.")
table([["Control", "Action"],
       ["Up / Down", "Choose a row."],
       ["Left / Right", "Change the row's pattern."],
       ["L1 / R1", "Repeats −1 / +1 (1–64)."],
       ["A", "On + ADD PATTERN: add the current pattern. On a row: duplicate it below."],
       ["X", "Delete the row."],
       ["Select+Up / Down", "Move the row up or down."],
       ["Y", "Edit that row's pattern (jumps to the pattern screen)."],
       ["Select+R1", "Song mode on / off."],
       ["Start", "Play / stop."],
       ["B", "Back to the pattern screen."]], [42, 128])
P("The chain saves automatically. Naming and saving songs, and downloading them, are on the web page.")
H2("Routing page (Select+A)")
P("Each connected USB MIDI device is a row; the columns are where its MIDI goes. Tick a box with <b>A</b>. "
  "<b>DRUMS</b> means that device plays Drum808's sounds on channel 10 and drives the patterns with its clock. "
  "A green dot shows a device is sending. Settings are saved by device name, so they come back when you replug.")
P("Until you change anything: the T5 sends to every other device and to DRUMS, and every other device sends to the T5 "
  "(so notes played on the FM-1 or a keyboard can be recorded on the T5).")
bullets(["Channel 10 notes are played by Drum808 and not passed on to the synths. Set <b>forward_drum_channel = yes</b> in config.ini to pass them on too.",
         "SysEx passes through unchanged, so sending FM-1 voices from the T5 works through the hub.",
         "To play the FM-1 straight from a keyboard, tick the FM-1 column on the keyboard's row."])
H2("Mixer page (Select+L1)")
P("A level for the whole kit (MASTER) and for each of the 12 drums, from 0 to 127. <b>100 is normal</b>, 0 is silent and above "
  "100 is a little louder. Levels are saved with the song, and apply to everything Drum808 plays: its patterns, channel 10 notes "
  "from the T5 and the sounds you audition.")
table([["Control", "Action"],
       ["Up / Down", "Choose MASTER or a drum."],
       ["Left / Right", "Level −5 / +5 (hold Select for steps of 15; hold the D-pad to repeat)."],
       ["X", "Reset to 100."],
       ["A", "Hear the drum (on MASTER: kick, snare and hat)."],
       ["Start", "Play / stop."],
       ["B, or Select+L1", "Back to the pattern screen."]], [42, 128])
P("The T5's DRUMS track volume (MIDI volume on channel 10) applies on top as an overall level; the Mixer page shows "
  "<b>T5 VOL</b> next to MASTER when it's turned down. Exported T5 songs aren't changed by the mixer, because the T5's drum "
  "notes play back through Drum808, where the mixer applies anyway.")
H2("Sounds and kits")
P("A kit is a folder in <b>kits/</b> with one file per drum, named by its note number, e.g. <b>36_kick.wav</b>. "
  "The included <b>808</b> kit was synthesised specially for Drum808. You can add kits from the web page (below) or by copying "
  "files onto the SD card; WAV, OGG, FLAC and MP3 all work.")

H2("The Drum808 web page")
P("Open the address shown on the RG35XX (for example <b>http://192.168.1.50:8080</b>) on a phone or PC on the same Wi-Fi, and "
  "enter the PIN. The page only works while Drum808 is open.")
table([["Tab", "What's there"],
       ["Patterns", "The grid: tap a step to cycle off → on → accent. Tap a drum name to hear it on the RG35XX. Pattern buttons 1–16, tempo, Play/Stop, Copy, Paste, Clear. The playing step is highlighted."],
       ["Song", "Song name and Save, New song, song mode, the chain editor (pattern, repeats, move, delete), downloads, Send to T5, and the list of saved songs (load, download, delete, upload)."],
       ["Mixer", "Sliders for MASTER and each drum, a ▶ to hear each drum, and 100 to reset a level."],
       ["Routing", "The same tick-box grid as on the device."],
       ["Kits", "Choose the kit in use, create a kit (optionally a copy of another), and per drum: preview ▶, Upload and remove ✕. Changes to the kit in use apply straight away."]],
      [28, 142])
H3("Downloads on the Song tab")
table([["Download", "Use it for"],
       ["T5 song (.t5s)", "Opening the song on the T5 (see chapter 4)."],
       ["MIDI file (.mid)", "The whole arranged song, drums on channel 10, for a DAW."],
       ["Backup (.json)", "A Drum808 song file you can upload to Drum808 again later."]], [42, 128])
H2("Settings: config.ini")
P("In the app's folder on the SD card (<b>MUOS/application/Drum808</b>). Edit it on a PC, then restart the app.")
table([["Setting", "Default", "Meaning"],
       ["midi_channel", "10", "Channel for drums, or <b>all</b>."],
       ["kit", "808", "Kit folder in use (also set from the web page)."],
       ["controller_match", "T5", "Part of the USB name that marks your sequencer (the hub's controller)."],
       ["forward_drum_channel", "no", "Also send channel 10 notes on to the synths."],
       ["default_bpm", "120", "Tempo when there is no T5 clock (first start)."],
       ["web_port", "8080", "Port for the web page."],
       ["t5_address", "t5seq.local", "Where Send to T5 sends songs (saved automatically when a send works)."]], [52, 28, 90])
H2("Files in the app folder")
table([["File", "Holds"],
       ["patterns.json", "The current patterns, chain, tempo and song name (saved automatically)."],
       ["songs/", "Songs saved by name."],
       ["kits/", "Sound kits."],
       ["routing.json", "Routing choices."],
       ["buttons.json", "Your button setup."],
       ["web_pin.txt", "The web page PIN. Change it here if you like (4–10 digits)."],
       ["drum808.log", "What happened last run: devices found, errors. Useful for troubleshooting."]], [42, 128])
story.append(Spacer(1, 10))

# ---------------------------------------------------------------- 4
H1("4  Making a song on the RG35XX for the T5")
steps(["Build your patterns on the RG35XX (on the device or the web page).",
       "Make a chain on the Song page or the web page's Song tab, and try it in song mode.",
       "On the web page's Song tab, give the song a name and press <b>Save</b>.",
       "Make sure the T5's Wi-Fi is on and it is on the same network.",
       "Press <b>Send to T5</b> (leave <b>load it</b> ticked to open it on the T5 straight away)."])
P("If <b>t5seq.local</b> isn't found, type the IP address from the T5's WIFI page into the address box. Without Wi-Fi, "
  "download <b>T5 song (.t5s)</b>, copy it into the <b>songs</b> folder on the T5's SD card, and load it from FILES on the T5.")
H2("What arrives on the T5")
table([["On the RG35XX", "On the T5"],
       ["Patterns used in the chain, in order", "Clips 1–8 (scenes S1–S8) on the DRUMS track. Without a chain, every non-empty pattern."],
       ["Accents", "Louder hits (velocity 127; normal hits 100)."],
       ["The drums you used", "The DRUMS track's kit. If more than 8 drums are used, the rest go on track 8 as DRUMS 2."],
       ["Tempo", "The song's tempo."],
       ["Other tracks", "PART 1–4 and TRACK 6–8 arrive empty with the T5's usual settings, ready for you to add bass, chords and melody."]],
      [52, 118])
note("The T5 has 8 clips per track and up to 64 hits per clip, and it doesn't have a song chain: you launch scenes yourself. "
     "If anything doesn't fit, the Song tab tells you before you send.", "Limits")
note("Loading a song replaces the one on the T5. Save your T5 song first (FILES → SAVE NEW) if you want to keep it.", "Careful")

# ---------------------------------------------------------------- 5
H1("5  Troubleshooting")
table([["Problem", "Try this"],
       ["T5 shows NO HOST", "Nothing is reading its MIDI. Check it's plugged into the hub (and Drum808 is open), the H2MIDI Pro, or a computer."],
       ["No drums from the RG35XX", "Turn up the RG35XX's volume. Check the drum track sends on channel 10, and that DRUMS is ticked on the T5's row in Routing."],
       ["FM-1 silent through the RG35XX", "Use a powered hub. Check the FM-1 is ticked on the T5's row in Routing, and that the FM-1 appears on the second line of the Drum808 screen."],
       ["Patterns don't follow the T5", "The top line should say EXT while the T5 runs. If it says INT, the T5's clock isn't arriving: check DRUMS is ticked on its row."],
       ["Drum808 goes silent after a while (playhead still moving)", "That's muOS power saving. In muOS's Power Settings turn off <b>Mute on Display Timeout</b>, and set <b>Idle Input Display Timeout</b> and <b>Idle Input Sleep Timeout</b> to disabled."],
       ["Occasional clicks from the RG35XX", "Short audio gaps (\"underrun\" in drum808_errors.txt). Drum808 uses a very small audio buffer for low delay; a slightly bigger one can be set if this bothers you."],
       ["A drum is missing or too quiet", "Check its level on the Mixer page and the T5's DRUMS track volume."],
       ["Buttons do the wrong thing", "Delete buttons.json in the app folder and run the button setup again."],
       ["Web page won't open", "Drum808 must be open. Use the exact address from the screen, including http:// and :8080, on the same Wi-Fi. If the screen says NO WI-FI, connect the RG35XX in muOS settings."],
       ["Send to T5 fails", "Check the T5's Wi-Fi is on, try its IP address instead of t5seq.local, and make sure the T5 has the updated firmware (it has a Songs tab)."],
       ["The RG35XX won't boot", "Use a freshly flashed card in TF1, charge it, and give the first boot a few minutes. Never click Format in Windows pop-ups for the card."],
       ["Something else", "Look at drum808.log in the app folder: it lists the devices found and any errors."]], [52, 118])

# ---------------------------------------------------------------- quick ref
story.append(PageBreak())
H1("Quick reference")
H2("Drum808 (RG35XX)")
table([["Anywhere", "Pattern screen", "Song page (Select+B)"],
       ["Menu / hold Start: exit<br/>Select+A: routing<br/>Select+B: song page<br/>Select+L1: mixer<br/>Select+R1: song mode",
        "A step · X accent · B hear<br/>L1/R1 pattern · L2/R2 tempo<br/>Start play · Y copy<br/>Select+Y paste · Select+X clear",
        "Left/Right pattern · L1/R1 repeats<br/>A add/duplicate · X delete<br/>Select+Up/Down move<br/>Y edit pattern · B back"]],
      [52, 59, 59])
H2("T5 Sequencer")
table([["Board", "Screen", "Files"],
       ["BOOT press: play/stop<br/>BOOT hold: power off",
        "Tap steps: open editor<br/>Tap name: mute<br/>Hold name: settings (channel, volume, record)<br/>CLIPS: tap play · hold edit · S1–S8 scenes",
        "SAVE NEW · SAVE OVER · LOAD<br/>EXPORT MIDI · RESET ALL (×2)<br/>SYSEX &gt; · WIFI"]],
      [44, 70, 56])

doc = Doc("/home/claude/manual/T5 and Drum808 User Manual.pdf")
doc.multiBuild(story)
print("built")
