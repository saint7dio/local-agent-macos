import SwiftUI

extension View {
    /// Use for navigation and input surfaces, keeping message and code rows matte.
    func agentGlass<S: InsettableShape>(in shape: S, tint: Color? = nil) -> some View {
        modifier(AgentGlassSurface(shape: shape, tint: tint))
    }
}

private struct AgentGlassSurface<S: InsettableShape>: ViewModifier {
    let shape: S
    let tint: Color?
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast

    func body(content: Content) -> some View {
        if reduceTransparency || contrast == .increased {
            content
                .background(tint ?? .clear, in: shape)
                .background(AgentTheme.panel, in: shape)
                .overlay(shape.strokeBorder(Color.white.opacity(0.42)).allowsHitTesting(false))
        } else {
            glass(content)
        }
    }

    @ViewBuilder private func glass(_ content: Content) -> some View {
        #if compiler(>=6.2)
        if #available(macOS 26.0, *) {
            content.glassEffect(.regular.tint(tint), in: shape)
        } else {
            material(content)
        }
        #else
        material(content)
        #endif
    }

    private func material(_ content: Content) -> some View {
        content
            .background(tint ?? .clear, in: shape)
            .background(.regularMaterial, in: shape)
            .overlay(shape.strokeBorder(AgentTheme.line).allowsHitTesting(false))
    }
}
