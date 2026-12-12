import AppKit
import ApplicationServices
import CoreGraphics
import Foundation

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8)); exit(1)
}

// Development-only acceptance helper. It never asks for new macOS permissions,
// targets only this bundle, and is not included in the application build.

func attr(_ el: AXUIElement, _ key: String) -> AnyObject? {
    var result: CFTypeRef?
    guard AXUIElementCopyAttributeValue(el, key as CFString, &result) == .success else { return nil }
    return result
}
let arguments = Array(CommandLine.arguments.dropFirst())
guard AXIsProcessTrusted(), let app = NSWorkspace.shared.runningApplications.first(where: { $0.bundleIdentifier == "local.agent.desktop" }) else { fail("Target app/accessibility unavailable") }
let root = AXUIElementCreateApplication(app.processIdentifier)
var nodes: [AXUIElement] = []
func walk(_ el: AXUIElement, _ depth: Int = 0) {
    guard depth < 30, nodes.count < 3000 else { return }
    let role = attr(el, kAXRoleAttribute) as? String ?? ""
    if role == "AXMenuBar" { return }
    let index = nodes.count; nodes.append(el)
    let title = attr(el, kAXTitleAttribute) as? String ?? ""
    let label = attr(el, kAXDescriptionAttribute) as? String ?? ""
    let enabled = attr(el, kAXEnabledAttribute) as? Bool ?? true
    if arguments.first == "snapshot" { print("\(index) \(String(repeating: " ", count: depth))\(role) enabled=\(enabled) title=\(title) label=\(label) id=\(attr(el,kAXIdentifierAttribute) as? String ?? "")") }
    for child in attr(el, kAXChildrenAttribute) as? [AXUIElement] ?? [] { walk(child, depth + 1) }
}
walk(root)
if arguments.first == "activate" { app.activate(options: [.activateAllWindows]) }
else if arguments.first == "quit" { print(app.terminate()) }
else if arguments.first == "close-window" {
    guard let window = (attr(root,kAXWindowsAttribute) as? [AXUIElement])?.first,
          let close = attr(window,kAXCloseButtonAttribute) else { fail("Window close button missing") }
    app.activate(options:[.activateAllWindows]);RunLoop.current.run(until:Date().addingTimeInterval(0.2))
    print(AXUIElementPerformAction(close as! AXUIElement,kAXPressAction as CFString).rawValue)
    RunLoop.current.run(until:Date().addingTimeInterval(0.2))
}
else if arguments.first == "press-label" || arguments.first == "press-id" {
    guard arguments.count == 2 else { fail("Label required") }
    app.activate(options: [.activateAllWindows]); RunLoop.current.run(until: Date().addingTimeInterval(0.3))
    nodes = []; walk(root)
    let attribute = arguments.first == "press-id" ? kAXIdentifierAttribute : kAXDescriptionAttribute
    let matches = nodes.filter { (attr($0, attribute) as? String ?? "") == arguments[1] }
    guard matches.count == 1 else { fail("Target must match uniquely") }
    print(AXUIElementPerformAction(matches[0], kAXPressAction as CFString).rawValue)
    RunLoop.current.run(until: Date().addingTimeInterval(0.3))
}
else if arguments.first == "type-label" {
    guard arguments.count == 3 else { fail("Label/text required") }
    app.activate(options: [.activateAllWindows]); RunLoop.current.run(until: Date().addingTimeInterval(0.3))
    nodes = []; walk(root)
    let matches = nodes.filter { (attr($0,kAXDescriptionAttribute) as? String ?? "") == arguments[1] }
    guard matches.count == 1, ["AXTextField","AXTextArea"].contains(attr(matches[0],kAXRoleAttribute) as? String ?? ""), NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier else { fail("Unique focused target app required") }
    guard AXUIElementSetAttributeValue(matches[0],kAXFocusedAttribute as CFString,kCFBooleanTrue) == .success else { fail("Focus failed") }
    RunLoop.current.run(until:Date().addingTimeInterval(0.2))
    func key(_ code:CGKeyCode,_ flags:CGEventFlags = []) {
        for down in [true,false] {
            let event = CGEvent(keyboardEventSource:nil,virtualKey:code,keyDown:down)!
            event.flags = flags; event.postToPid(app.processIdentifier)
        }
        RunLoop.current.run(until:Date().addingTimeInterval(0.15))
    }
    key(0,.maskCommand)
    let bytes = Array(arguments[2].utf16)
    if !bytes.isEmpty {
        for down in [true,false] {
            let event = CGEvent(keyboardEventSource:nil,virtualKey:0,keyDown:down)!
            bytes.withUnsafeBufferPointer { event.keyboardSetUnicodeString(stringLength:bytes.count,unicodeString:$0.baseAddress!) }
            event.postToPid(app.processIdentifier)
        }
    } else { key(51) }
    key(48)
    print("Typed and committed to target app")
}
else if arguments.first == "controls" {
    var values: [[String:Any]] = []
    for (index,node) in nodes.enumerated() {
        let role = attr(node, kAXRoleAttribute) as? String ?? ""
        if ["AXRadioButton", "AXCheckBox", "AXTextField", "AXTextArea", "AXPopUpButton"].contains(role) {
            values.append(["index":index,"role":role,"label":attr(node,kAXDescriptionAttribute) as? String ?? "", "value":attr(node,kAXValueAttribute) ?? ""])
        }
    }
    print(String(data: try! JSONSerialization.data(withJSONObject: values, options: [.prettyPrinted,.sortedKeys]), encoding:.utf8)!)
}
else if arguments.first == "windows" {
    let windows = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID) as? [[String:Any]] ?? []
    for window in windows where window[kCGWindowOwnerPID as String] as? pid_t == app.processIdentifier {
        print("id=\(window[kCGWindowNumber as String] ?? "") layer=\(window[kCGWindowLayer as String] ?? "") bounds=\(window[kCGWindowBounds as String] ?? "")")
    }
} else if let action = arguments.first, action != "snapshot" {
    guard arguments.count >= 2, let index = Int(arguments[1]), nodes.indices.contains(index) else { fail("Invalid node") }
    let node = nodes[index]
    if ["press", "set", "toggle"].contains(action) {
        app.activate(options: [.activateAllWindows])
        RunLoop.current.run(until: Date().addingTimeInterval(0.2))
    }
    switch action {
    case "press": print(AXUIElementPerformAction(node, kAXPressAction as CFString).rawValue)
    case "set":
        guard arguments.count == 3 else { fail("Missing value") }
        print(AXUIElementSetAttributeValue(node, kAXValueAttribute as CFString, arguments[2] as CFString).rawValue)
    case "value": print(attr(node, kAXValueAttribute) ?? "")
    case "actions":
        var actions: CFArray?
        print(AXUIElementCopyActionNames(node, &actions).rawValue)
        print(actions ?? [] as CFArray)
    case "show-menu": print(AXUIElementPerformAction(node,"AXShowMenu" as CFString).rawValue)
    case "toggle": print(AXUIElementSetAttributeValue(node, kAXValueAttribute as CFString, kCFBooleanTrue).rawValue)
    default: fail("Unknown action")
    }
    RunLoop.current.run(until: Date().addingTimeInterval(0.2))
}
