import ApplicationServices
import Foundation

func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success else { return nil }
    return value
}

func readSelection() {
    let system = AXUIElementCreateSystemWide()
    AXUIElementSetMessagingTimeout(system, 0.25)
    guard let focused = attribute(system, kAXFocusedUIElementAttribute),
        CFGetTypeID(focused) == AXUIElementGetTypeID() else { return }
    let element = focused as! AXUIElement
    guard let role = attribute(element, kAXRoleAttribute) as? String,
        role != kAXSecureTextFieldSubrole,
        attribute(element, kAXSubroleAttribute) as? String != kAXSecureTextFieldSubrole,
        let text = attribute(element, kAXSelectedTextAttribute) as? String else { return }
    print(String(text.trimmingCharacters(in: .whitespacesAndNewlines).prefix(4000)), terminator: "")
}

guard AXIsProcessTrusted() else { exit(1) }
if CommandLine.arguments.dropFirst().first == "--read" {
    readSelection()
    exit(0)
}

// Only event type and mouse position leave the tap. Every event is returned unchanged.
func emit(_ kind: String, _ event: CGEvent) {
    let point = event.location
    let clicks = event.getIntegerValueField(.mouseEventClickState)
    print("\(kind) \(Int(point.x.rounded())) \(Int(point.y.rounded())) \(clicks)")
    fflush(stdout)
}

var eventTap: CFMachPort?
let eventTypes: [CGEventType] = [.leftMouseDown, .leftMouseUp, .rightMouseDown, .otherMouseDown, .keyDown, .scrollWheel]
let eventMask = eventTypes.reduce(CGEventMask(0)) { $0 | (CGEventMask(1) << $1.rawValue) }
eventTap = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .tailAppendEventTap, options: .defaultTap,
    eventsOfInterest: eventMask, callback: { _, type, event, _ in
        switch type {
        case .tapDisabledByTimeout, .tapDisabledByUserInput:
            if let eventTap { CGEvent.tapEnable(tap: eventTap, enable: true) }
        case .leftMouseDown: emit("down", event)
        case .leftMouseUp: emit("up", event)
        case .rightMouseDown, .otherMouseDown, .scrollWheel: emit("dismiss", event)
        case .keyDown:
            print("key")
            fflush(stdout)
        default: break
        }
        return Unmanaged.passUnretained(event)
    }, userInfo: nil)
guard let eventTap, let source = CFMachPortCreateRunLoopSource(nil, eventTap, 0) else { exit(1) }
DispatchQueue.global().async {
    _ = FileHandle.standardInput.readDataToEndOfFile()
    exit(0)
}
CFRunLoopAddSource(CFRunLoopGetCurrent(), source, .commonModes)
CGEvent.tapEnable(tap: eventTap, enable: true)
CFRunLoopRun()
