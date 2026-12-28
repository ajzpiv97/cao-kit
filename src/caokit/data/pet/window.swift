// The desktop pet's window. It only draws and passes on what the human does: `caokit/pet.py`
// starts it and decides what it says. One JSON object per line comes in (`Shown`), and one goes out
// for each thing the human does. It closes when its input ends.
//
// Usage: caokit-pet SESSION ART_FOLDER
import AppKit
import SwiftUI

enum Mood: String, CaseIterable, Decodable { case working, question, done, problem, asleep }
enum Look: String, CaseIterable { case robot = "Robot general", general = "General", cat = "Cat" }

/// What to show. The names are the keys of `Conversation.state` in `pet_state.py`.
struct Shown: Decodable {
    var mood = Mood.asleep
    var title = ""
    var text = ""
    var full = ""
    var open = false
    var expanded = false
    var note = ""
    var sending = false
    var sound = ""
    var giveBack = ""
}

let session = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : ""
let artFolder = URL(fileURLWithPath: CommandLine.arguments.count > 2 ? CommandLine.arguments[2] : ".")

/// Tell `pet.py` what the human did.
func tell(_ what: String, _ more: [String: Any] = [:]) {
    var line = try! JSONSerialization.data(withJSONObject: more.merging(["do": what]) { $1 })
    line.append(10)
    FileHandle.standardOutput.write(line)
}

// MARK: the pet

struct Pet: View {
    var look: Look, mood: Mood, t: Double
    var own: NSImage?  // the human's drawing, instead of ours

    var body: some View {
        if let own {
            Image(nsImage: own).resizable().interpolation(.high).scaledToFit().frame(width: 150, height: 150)
                .offset(y: sin(t * (mood == .working ? 5 : 2)) * 1.8).frame(width: 150, height: 155)
        } else { drawn }
    }
    var drawn: some View {
        Canvas { c, _ in
            let bob = sin(t * (mood == .working ? 5 : 2)) * (mood == .asleep ? 0.8 : 1.8)
            c.fill(Path(ellipseIn: CGRect(x: 34, y: 143, width: 72, height: 9)), with: .color(.black.opacity(0.18)))
            c.translateBy(x: 0, y: bob)
            uniform(&c); if mood == .working { clipboard(&c) }
            head(&c); face(&c); cap(&c); arms(&c); if look == .robot { rank(&c) }; extras(&c)
        }.frame(width: 150, height: 155)
    }

    var skin: Color {
        switch look { case .general: Color(red: 0.96, green: 0.78, blue: 0.62)
        case .cat: Color(red: 0.97, green: 0.66, blue: 0.33)
        case .robot: Color(red: 0.74, green: 0.80, blue: 0.87) }
    }
    let olive = Color(red: 0.36, green: 0.43, blue: 0.27), dark = Color(red: 0.23, green: 0.28, blue: 0.18)
    let gold = Color(red: 0.98, green: 0.78, blue: 0.25), ink = Color(red: 0.16, green: 0.13, blue: 0.12)

    func uniform(_ c: inout GraphicsContext) {
        c.fill(Path(roundedRect: CGRect(x: 40, y: 94, width: 60, height: 53), cornerRadius: 20), with: .color(olive))
        c.fill(Path { p in p.move(to: CGPoint(x: 58, y: 98)); p.addLine(to: CGPoint(x: 82, y: 98)); p.addLine(to: CGPoint(x: 70, y: 114)) }, with: .color(.white))
        c.fill(Path { p in p.move(to: CGPoint(x: 67, y: 100)); p.addLine(to: CGPoint(x: 73, y: 100)); p.addLine(to: CGPoint(x: 70, y: 116)) }, with: .color(.red.opacity(0.8)))
        for (i, color) in [Color.red, .blue, .green].enumerated() {
            c.fill(Path(CGRect(x: 80 + Double(i) * 5, y: 116, width: 4, height: 5)), with: .color(color.opacity(0.85)))
            c.fill(Path(ellipseIn: CGRect(x: 79.5 + Double(i) * 5, y: 121, width: 5, height: 5)), with: .color(gold))
        }
        c.fill(Path(roundedRect: CGRect(x: 40, y: 134, width: 60, height: 5), cornerRadius: 1), with: .color(dark))
        c.fill(Path(roundedRect: CGRect(x: 65, y: 133, width: 10, height: 7), cornerRadius: 1.5), with: .color(gold))
    }
    func head(_ c: inout GraphicsContext) {
        if look == .cat {
            for s in [-1.0, 1.0] {
                c.fill(Path { p in p.move(to: CGPoint(x: 70 + s * 37, y: 62)); p.addLine(to: CGPoint(x: 70 + s * 41, y: 24)); p.addLine(to: CGPoint(x: 70 + s * 14, y: 42)) }, with: .color(skin))
                c.fill(Path { p in p.move(to: CGPoint(x: 70 + s * 35, y: 54)); p.addLine(to: CGPoint(x: 70 + s * 37, y: 33)); p.addLine(to: CGPoint(x: 70 + s * 22, y: 44)) }, with: .color(.pink.opacity(0.6)))
            }
        }
        if look == .general { for x in [31.0, 99.0] { c.fill(Path(ellipseIn: CGRect(x: x, y: 64, width: 10, height: 14)), with: .color(skin)) } }
        if look == .robot {
            for x in [29.0, 103.0] { c.fill(Path(roundedRect: CGRect(x: x, y: 60, width: 8, height: 18), cornerRadius: 3), with: .color(.gray)) }
            c.fill(Path(roundedRect: CGRect(x: 35, y: 38, width: 70, height: 60), cornerRadius: 15), with: .color(skin))
            c.fill(Path(roundedRect: CGRect(x: 38, y: 40, width: 64, height: 28), cornerRadius: 12), with: .color(.white.opacity(0.35)))
            c.fill(Path(roundedRect: CGRect(x: 41, y: 55, width: 58, height: 38), cornerRadius: 11), with: .color(ink))
            for x in [38.0, 102.0] { c.fill(Path(ellipseIn: CGRect(x: x - 1.5, y: 91, width: 3, height: 3)), with: .color(.gray)) }
        } else {
            c.fill(Path(ellipseIn: CGRect(x: 34, y: 36, width: 72, height: 64)), with: .color(skin))
        }
    }
    func face(_ c: inout GraphicsContext) {
        let blink = t.truncatingRemainder(dividingBy: 3.7) < 0.14
        let glance = mood == .working ? sin(t * 1.6) * 3 : 0
        let eye = look == .robot ? Color.cyan : ink
        for x in [57.0, 83.0] {
            if mood == .asleep || blink || (mood == .done && look != .robot) {
                let up = mood == .done ? -5.0 : 4.0
                c.stroke(Path { p in p.move(to: CGPoint(x: x - 5, y: 70)); p.addQuadCurve(to: CGPoint(x: x + 5, y: 70), control: CGPoint(x: x, y: 70 + up)) }, with: .color(eye), style: StrokeStyle(lineWidth: 2.6, lineCap: .round))
            } else {
                let h = mood == .question || mood == .problem ? 13.0 : 11.0
                c.fill(Path(ellipseIn: CGRect(x: x - 4.5 + glance, y: 70 - h / 2, width: 9, height: h)), with: .color(eye))
                c.fill(Path(ellipseIn: CGRect(x: x - 0.5 + glance, y: 71 - h / 2, width: 3.2, height: 3.2)), with: .color(.white))
            }
        }
        if look != .robot { for x in [42.0, 88.0] { c.fill(Path(ellipseIn: CGRect(x: x, y: 77, width: 10, height: 6)), with: .color(.red.opacity(0.22))) } }
        let mouth: Path = Path { p in
            switch mood {
            case _ where look == .robot: p.move(to: CGPoint(x: 64, y: 89)); p.addQuadCurve(to: CGPoint(x: 76, y: 89), control: CGPoint(x: 70, y: mood == .problem ? 85 : mood == .done ? 94 : 90))
            case .question: p.addEllipse(in: CGRect(x: 67, y: 86, width: 6, height: 6))
            case .problem: p.move(to: CGPoint(x: 64, y: 91)); p.addQuadCurve(to: CGPoint(x: 76, y: 91), control: CGPoint(x: 70, y: 85))
            case .done: p.move(to: CGPoint(x: 62, y: 85)); p.addQuadCurve(to: CGPoint(x: 78, y: 85), control: CGPoint(x: 70, y: 95))
            default: p.move(to: CGPoint(x: 66, y: 88)); p.addQuadCurve(to: CGPoint(x: 74, y: 88), control: CGPoint(x: 70, y: 90))
            }
        }
        c.stroke(mouth, with: .color(eye), style: StrokeStyle(lineWidth: 2.2, lineCap: .round))
        if look == .general {
            for s in [-1.0, 1.0] {
                c.fill(Path { p in p.move(to: CGPoint(x: 70, y: 78)); p.addQuadCurve(to: CGPoint(x: 70 + s * 20, y: 80), control: CGPoint(x: 70 + s * 11, y: 74)); p.addQuadCurve(to: CGPoint(x: 70, y: 84), control: CGPoint(x: 70 + s * 9, y: 89)) }, with: .color(Color(white: 0.45)))
            }
        }
        if look == .robot {  // a mustache made of light
            for s in [-1.0, 1.0] { for i in 0..<5 {
                let d = Double(i)
                c.fill(Path(roundedRect: CGRect(x: 70 + s * (2.2 + d * 3.9) - 1.5, y: 77.5 + d * d * 0.16, width: 3, height: 7.5 - d * 1.1), cornerRadius: 1), with: .color(.cyan.opacity(0.95)))
            } }
        }
        if look == .cat {
            c.fill(Path { p in p.move(to: CGPoint(x: 66, y: 78)); p.addLine(to: CGPoint(x: 74, y: 78)); p.addLine(to: CGPoint(x: 70, y: 83)) }, with: .color(.pink))
            for s in [-1.0, 1.0] { for y in [-3.0, 3.0] {
                c.stroke(Path { p in p.move(to: CGPoint(x: 70 + s * 20, y: 82 + y / 2)); p.addLine(to: CGPoint(x: 70 + s * 42, y: 81 + y * 1.6)) }, with: .color(ink.opacity(0.55)), lineWidth: 1.3)
            } }
        }
    }
    func cap(_ c: inout GraphicsContext) {
        c.fill(Path { p in
            p.move(to: CGPoint(x: 40, y: 46)); p.addQuadCurve(to: CGPoint(x: 30, y: 27), control: CGPoint(x: 31, y: 38))
            p.addQuadCurve(to: CGPoint(x: 110, y: 27), control: CGPoint(x: 70, y: 0)); p.addQuadCurve(to: CGPoint(x: 100, y: 46), control: CGPoint(x: 109, y: 38))
        }, with: .color(olive))
        c.fill(Path(roundedRect: CGRect(x: 39, y: 40, width: 62, height: 9), cornerRadius: 2), with: .color(dark))
        c.fill(Path { p in p.move(to: CGPoint(x: 39, y: 48)); p.addQuadCurve(to: CGPoint(x: 101, y: 48), control: CGPoint(x: 70, y: 44)); p.addQuadCurve(to: CGPoint(x: 39, y: 48), control: CGPoint(x: 70, y: 68)) }, with: .color(ink))
        c.fill(star(CGPoint(x: 70, y: 28), 9), with: .color(gold))
    }
    /// Gold shoulder boards, cap braid and an antenna.
    func rank(_ c: inout GraphicsContext) {
        for s in [-1.0, 1.0] {
            let x = 70 + s * 28
            for i in 0..<5 { c.fill(Path(roundedRect: CGRect(x: x - 9 + Double(i) * 3.8, y: 102, width: 2.6, height: 8), cornerRadius: 1), with: .color(gold.opacity(0.85))) }
            c.fill(Path(roundedRect: CGRect(x: x - 11, y: 96, width: 22, height: 8), cornerRadius: 4), with: .color(gold))
            c.fill(star(CGPoint(x: x, y: 100), 3), with: .color(dark))
        }
        c.stroke(Path { p in p.move(to: CGPoint(x: 41, y: 41)); p.addLine(to: CGPoint(x: 99, y: 41)) }, with: .color(gold), lineWidth: 1.6)
        c.stroke(Path { p in p.move(to: CGPoint(x: 45, y: 53)); p.addQuadCurve(to: CGPoint(x: 95, y: 53), control: CGPoint(x: 70, y: 62)) }, with: .color(gold), style: StrokeStyle(lineWidth: 2, lineCap: .round))
        c.stroke(Path { p in p.move(to: CGPoint(x: 107, y: 60)); p.addLine(to: CGPoint(x: 116, y: 34)) }, with: .color(.gray), lineWidth: 2.2)
        let on = mood != .asleep && sin(t * (mood == .working ? 9 : 4)) > -0.2
        let light: Color = mood == .problem ? .red : mood == .question ? .yellow : mood == .done ? .green : .cyan
        c.fill(Path(ellipseIn: CGRect(x: 111.5, y: 26, width: 9, height: 9)), with: .color(on ? light : .gray))
    }
    func star(_ o: CGPoint, _ r: Double) -> Path {
        Path { p in
            for i in 0..<10 {
                let a = Double(i) * .pi / 5 - .pi / 2, d = i % 2 == 0 ? r : r * 0.45
                let q = CGPoint(x: o.x + cos(a) * d, y: o.y + sin(a) * d)
                i == 0 ? p.move(to: q) : p.addLine(to: q)
            }
            p.closeSubpath()
        }
    }
    func arm(_ c: inout GraphicsContext, _ points: [CGPoint]) {
        c.stroke(Path { p in p.addLines(points) }, with: .color(dark), style: StrokeStyle(lineWidth: 12, lineCap: .round, lineJoin: .round))
        let hand = points.last!
        c.fill(Path(ellipseIn: CGRect(x: hand.x - 7.5, y: hand.y - 7.5, width: 15, height: 15)), with: .color(skin))
    }
    func arms(_ c: inout GraphicsContext) {
        let rest = [CGPoint(x: 44, y: 106), CGPoint(x: 33, y: 126)]
        switch mood {
        case .working:
            arm(&c, [CGPoint(x: 44, y: 106), CGPoint(x: 38, y: 122), CGPoint(x: 50, y: 131)])
            arm(&c, [CGPoint(x: 96, y: 106), CGPoint(x: 104, y: 122), CGPoint(x: 86 + sin(t * 9) * 4, y: 122)])
        case .question: arm(&c, rest); arm(&c, [CGPoint(x: 97, y: 106), CGPoint(x: 117, y: 88), CGPoint(x: 121 + sin(t * 6) * 5, y: 58)])
        case .done: arm(&c, rest); arm(&c, [CGPoint(x: 97, y: 106), CGPoint(x: 124, y: 86), CGPoint(x: 105, y: 55)])
        case .problem: for s in [-1.0, 1.0] { arm(&c, [CGPoint(x: 70 + s * 27, y: 106), CGPoint(x: 70 + s * 48, y: 92), CGPoint(x: 70 + s * 38, y: 66)]) }
        case .asleep: arm(&c, rest); arm(&c, [CGPoint(x: 96, y: 106), CGPoint(x: 107, y: 126)])
        }
    }
    func clipboard(_ c: inout GraphicsContext) {
        c.fill(Path(roundedRect: CGRect(x: 52, y: 108, width: 38, height: 34), cornerRadius: 3), with: .color(.brown))
        c.fill(Path(CGRect(x: 55, y: 112, width: 32, height: 28)), with: .color(.white))
        for i in 0..<4 { c.fill(Path(CGRect(x: 58, y: 116 + Double(i) * 6, width: i == 3 ? 12 : 24, height: 2)), with: .color(.gray.opacity(0.6))) }
    }
    func extras(_ c: inout GraphicsContext) {
        if mood == .asleep { for i in 0..<3 {
            let k = (t * 0.4 + Double(i) / 3).truncatingRemainder(dividingBy: 1)
            c.draw(Text("z").font(.system(size: 11 + k * 9, weight: .bold)).foregroundColor(.white.opacity(1 - k * 0.7)), at: CGPoint(x: 112 + k * 20, y: 52 - k * 38))
        } }
        if mood == .problem { c.fill(Path(ellipseIn: CGRect(x: 95, y: 55 + (t * 14).truncatingRemainder(dividingBy: 16), width: 6, height: 9)), with: .color(.cyan)) }
    }
}

// MARK: the bubble

struct Bubble: View {
    @ObservedObject var m: Model
    @State private var grab: (size: Size, mouse: NSPoint)?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 5) {
                Text(m.shown.title).font(.system(size: 13, weight: .bold)).padding(.horizontal, 8)
                if m.shown.expanded {
                    ScrollView {
                        Text(m.shown.full).font(.system(size: 12)).textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(height: m.size.tall)
                } else if !m.shown.text.isEmpty {
                    Text(m.shown.text).font(.system(size: 12)).lineLimit(5).fixedSize(horizontal: false, vertical: true)
                }
                if m.shown.mood != .asleep { talk }
            }
            .foregroundColor(.black).padding(.horizontal, 12).padding(.vertical, 9)
            .frame(width: m.size.left + m.size.right, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 13).fill(.white).shadow(color: .black.opacity(0.25), radius: 4, y: 2))
            .overlay(alignment: .topLeading) { handle(leftSide: true) }
            .overlay(alignment: .topTrailing) { handle(leftSide: false) }
            Path { p in p.move(to: .zero); p.addLine(to: CGPoint(x: 16, y: 0)); p.addLine(to: CGPoint(x: 8, y: 9)) }
                .fill(.white).frame(width: 16, height: 9).padding(.leading, m.size.left - 8)
        }.environment(\.colorScheme, .light)
    }

    @ViewBuilder var talk: some View {
        TextField("Message the General", text: $m.draft, axis: .vertical)
            .lineLimit(1...8).textFieldStyle(.roundedBorder).font(.system(size: 12)).onSubmit { m.send() }
        if !m.shown.note.isEmpty {
            Text(m.shown.note).font(.system(size: 11)).foregroundColor(.red).fixedSize(horizontal: false, vertical: true)
        }
        HStack {
            if !m.shown.full.isEmpty {
                Button(m.shown.expanded ? "Show less" : "Read it all") { tell("expand", ["on": !m.shown.expanded]) }
            }
            Spacer()
            Button("Open terminal") { tell("terminal") }
        }.buttonStyle(.link).font(.system(size: 11))
    }

    func handle(leftSide: Bool) -> some View {
        Image(systemName: leftSide ? "arrow.up.left" : "arrow.up.right")
            .font(.system(size: 9, weight: .bold)).foregroundColor(.gray.opacity(0.7))
            .frame(width: 22, height: 22).contentShape(Rectangle()).help("Drag to stretch")
            .gesture(DragGesture(minimumDistance: 0).onChanged { _ in
                let mouse = NSEvent.mouseLocation  // the window moves under the mouse, so measure on the screen
                let g = grab ?? (m.size, mouse)
                grab = g
                guard mouse != g.mouse else { return }
                m.stretch(from: g.size, dx: mouse.x - g.mouse.x, dy: mouse.y - g.mouse.y, leftSide: leftSide)
            }.onEnded { _ in grab = nil; m.save() })
    }
}

/// The bubble's reach to each side of the pet's middle, and the height of the whole message.
struct Size { var left: CGFloat = 135, right: CGFloat = 135, tall: CGFloat = 190 }

final class Model: ObservableObject {
    @Published var shown = Shown()
    @Published var draft = ""
    @Published var look = Look.robot
    @Published var size = Size()
    @Published var art: [Mood: NSImage] = [:]
    var muted = false
    var resized: () -> Void = {}
    private let saved = UserDefaults.standard

    init() {
        look = saved.string(forKey: "look").flatMap(Look.init) ?? .robot
        muted = saved.bool(forKey: "muted")
        if let s = saved.array(forKey: "size") as? [Double], s.count == 3 { size = Size(left: s[0], right: s[1], tall: s[2]) }
        loadArt()
    }

    func save() {
        saved.set(look.rawValue, forKey: "look")
        saved.set(muted, forKey: "muted")
        saved.set([size.left, size.right, size.tall].map(Double.init), forKey: "size")
    }

    /// One drawing per mood, or `pet.png` for all of them.
    func loadArt() {
        art = [:]
        for mood in Mood.allCases {
            art[mood] = [mood.rawValue, "pet"].lazy
                .compactMap { NSImage(contentsOf: artFolder.appendingPathComponent($0 + ".png")) }.first
        }
    }

    func show(_ new: Shown) {
        shown = new
        // Text that was not sent goes back in front of anything typed since.
        if !new.giveBack.isEmpty { draft = draft.isEmpty ? new.giveBack : new.giveBack + "\n" + draft }
        if !new.sound.isEmpty && !muted { NSSound(named: new.sound)?.play() }
    }

    func send() {
        guard !shown.sending, !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        tell("send", ["text": draft])
        draft = ""
    }

    /// The pet stays where it is, and the bubble grows to one side and up.
    func stretch(from start: Size, dx: CGFloat, dy: CGFloat, leftSide: Bool) {
        var s = start
        if leftSide { s.left = min(700, max(80, 230 - s.right, s.left - dx)) }
        else { s.right = min(700, max(80, 230 - s.left, s.right + dx)) }
        s.tall = min(700, max(60, s.tall + dy))
        size = s
        if !shown.expanded && !shown.full.isEmpty { tell("expand", ["on": true]) }
        resized()
    }
}

struct Desk: View {
    @ObservedObject var m: Model
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Spacer(minLength: 0)
            if m.shown.open {
                Bubble(m: m).padding(.leading, 10).transition(.scale(scale: 0.6, anchor: .bottom).combined(with: .opacity))
            }
            TimelineView(.periodic(from: .now, by: 1.0 / 15)) { now in
                Pet(look: m.look, mood: m.shown.mood,
                    t: now.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 10000), own: m.art[m.shown.mood])
            }.padding(.leading, m.size.left + 10 - 70)
        }
        .animation(.spring(duration: 0.3), value: m.shown.open)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomLeading)
    }
}

// MARK: the window

final class Panel: NSPanel { override var canBecomeKey: Bool { true } }  // so the bubble can be typed in

final class Stage: NSHostingView<Desk> {
    private let model: Model
    init(_ model: Model) { self.model = model; super.init(rootView: Desk(m: model)) }
    required init(rootView: Desk) { model = rootView.m; super.init(rootView: rootView) }
    @available(*, unavailable) required init?(coder: NSCoder) { fatalError() }

    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    /// Click the pet to open or close the bubble, drag it to move it.
    override func mouseDown(with event: NSEvent) {
        guard let window else { return }
        let at = event.locationInWindow
        guard at.y <= 155, abs(at.x - model.size.left - 10) <= 75 else { return super.mouseDown(with: event) }
        let next = window.nextEvent(matching: [.leftMouseDragged, .leftMouseUp])
        if next?.type == .leftMouseDragged { window.performDrag(with: event) } else { tell("toggle") }
    }

    override func menu(for event: NSEvent) -> NSMenu? {
        let menu = NSMenu()
        func add(_ title: String, _ action: Selector, on: Bool = false) {
            let item = menu.addItem(withTitle: title, action: action, keyEquivalent: "")
            item.target = self
            item.state = on ? .on : .off
        }
        menu.addItem(withTitle: session, action: nil, keyEquivalent: "")
        add("Open terminal", #selector(openTerminal))
        menu.addItem(.separator())
        for look in Look.allCases { add(look.rawValue, #selector(pick(_:)), on: look == model.look) }
        menu.addItem(.separator())
        add("Open my art folder", #selector(openArt))
        add("Reload my art", #selector(reloadArt))
        menu.addItem(.separator())
        add("Mute", #selector(mute), on: model.muted)
        menu.addItem(withTitle: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "")
        return menu
    }
    @objc func openTerminal() { tell("terminal") }
    @objc func pick(_ item: NSMenuItem) { model.look = Look(rawValue: item.title) ?? .robot; model.save() }
    @objc func openArt() {
        try? FileManager.default.createDirectory(at: artFolder, withIntermediateDirectories: true)
        NSWorkspace.shared.open(artFolder)
    }
    @objc func reloadArt() { model.loadArt() }
    @objc func mute() { model.muted.toggle(); model.save() }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)  // no Dock icon

// The menu is never seen, but without it Cmd-C, Cmd-V and the like do nothing in the text field.
let edit = NSMenu(title: "Edit")
edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
let bar = NSMenu()
bar.addItem(NSMenuItem())
bar.addItem(withTitle: "Edit", action: nil, keyEquivalent: "").submenu = edit
app.mainMenu = bar

let model = Model()
let stage = Stage(model)
let panel = Panel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
panel.isOpaque = false
panel.backgroundColor = .clear
panel.hasShadow = false
panel.level = .floating
panel.becomesKeyOnlyIfNeeded = true
panel.hidesOnDeactivate = false
panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
panel.contentView = stage

/// The middle of the pet's feet on the screen. Each session's pet keeps its own place.
var feet = NSPoint.zero
let placeKey = "place " + session

/// Fit the window around the bubble. Clicks go through where nothing is drawn.
func place() {
    let size = model.size
    panel.setFrame(
        NSRect(x: feet.x - size.left - 10, y: feet.y, width: size.left + size.right + 20, height: 155 + size.tall + 260),
        display: true)
}
if let p = UserDefaults.standard.array(forKey: placeKey) as? [Double], p.count == 2 { feet = NSPoint(x: p[0], y: p[1]) }
// The first start, or the screen it stood on is gone.
if !NSScreen.screens.contains(where: { $0.frame.contains(NSPoint(x: feet.x, y: feet.y + 75)) }) || feet == .zero {
    let area = NSScreen.main?.visibleFrame ?? .zero
    feet = NSPoint(x: area.maxX - 165, y: area.minY + 10)
}
place()
model.resized = place
NotificationCenter.default.addObserver(forName: NSWindow.didMoveNotification, object: panel, queue: .main) { _ in
    feet = NSPoint(x: panel.frame.minX + model.size.left + 10, y: panel.frame.minY)
    UserDefaults.standard.set([feet.x, feet.y].map(Double.init), forKey: placeKey)
}
panel.orderFrontRegardless()

Thread.detachNewThread {
    while let line = readLine() {
        guard let new = try? JSONDecoder().decode(Shown.self, from: Data(line.utf8)) else { continue }
        DispatchQueue.main.async { model.show(new) }
    }
    DispatchQueue.main.async { app.terminate(nil) }
}
app.run()
