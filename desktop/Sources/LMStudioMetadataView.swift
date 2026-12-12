import SwiftUI

struct StudioInstance: Decodable, Identifiable, Sendable {
    let id: String; let context_tokens: Int
}
struct StudioModelState: Decodable, Identifiable, Sendable {
    var id: String { key }
    let key: String; let type: String; let title: String; let size_bytes: Int64
    let format: String?; let quantization: String?; let params: String?
    let max_context_tokens: Int?; let loaded_instances: [StudioInstance]
    let vision: Bool?; let trained_for_tool_use: Bool?
}
struct StudioMetadata: Decodable, Sendable {
    let items: [StudioModelState]; let total_models: Int; let has_more: Bool
    let loaded_instances_count: Int; let checked_at: String; let endpoint: String; let source: String
}

struct LMStudioMetadataPanel: View {
    let value: StudioMetadata?
    let error: String?
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label("LM Studio · tatsächlicher Ladestand", systemImage: "memorychip").font(.headline)
            if let value {
                Text("\(value.loaded_instances_count) geladene Instanzen · \(value.total_models) Modelle · Stand: " + value.checked_at).font(.caption).foregroundStyle(.secondary)
                if value.loaded_instances_count > 1 {
                    Text("Mehrere Instanzen sind geladen. Auch andere Modellprogramme können Speicher belegen. Die App verändert den Ladestand nicht.").font(.callout).foregroundStyle(.orange)
                }
                DisclosureGroup("Modelle und Serverkontext anzeigen") {
                    ForEach(value.items) { model in
                        VStack(alignment: .leading, spacing: 5) {
                            HStack {
                                Text(model.title).fontWeight(.medium)
                                Spacer()
                                Text(model.loaded_instances.isEmpty ? "Nicht geladen" : "Geladen").foregroundStyle(model.loaded_instances.isEmpty ? Color.secondary : AgentTheme.accent)
                            }
                            Text(model.key).font(.system(.caption2, design: .monospaced)).textSelection(.enabled)
                            Text([model.type, model.format, model.quantization, model.params].compactMap { $0 }.joined(separator: " · ") + " · Dateigröße: " + ByteCountFormatter.string(fromByteCount: model.size_bytes, countStyle: .file)).font(.caption).foregroundStyle(.secondary)
                            ForEach(model.loaded_instances) { instance in
                                Text(instance.id + " · aktuell konfiguriert: \(instance.context_tokens) Tokens").font(.caption)
                            }
                            if let maximum = model.max_context_tokens { Text("Modellmaximum: \(maximum) Tokens").font(.caption2).foregroundStyle(.secondary) }
                        }.padding(.vertical, 7)
                    }
                    if value.has_more { Text("Es werden höchstens 100 Modelle angezeigt; geladene Modelle zuerst.").font(.caption).foregroundStyle(.secondary) }
                }
                Text("Serverangaben, keine RAM-Messung: Die Dateigröße entspricht nicht der Speicherbelegung. App-Eingabegrenzen gelten zusätzlich. Gemeldete Vision-/Werkzeugfähigkeiten geben keine neuen Rechte frei.").font(.caption).foregroundStyle(.secondary)
            } else {
                Text(error ?? "Ladestand noch nicht abgefragt.").font(.caption).foregroundStyle(.secondary)
                Text("Ein unbekannter Ladestand bedeutet nicht, dass kein Modell geladen ist. Textprofile bleiben separat bedienbar.").font(.caption).foregroundStyle(.secondary)
            }
        }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
    }
}
