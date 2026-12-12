"""UI status derived from recorded state. Never interprets model text as actions."""
import json

TOOL_LABELS={
 'read_file':'Ausgewählte Projektdatei lesen',
 'read_document':'Ausgewählten Dokumentauszug lesen',
 'context_lookup':'Passende Stellen in freigegebenen Zusatzdateien suchen',
 'focused_context':'Gezeigte Code- und Testausschnitte zusammenstellen',
 'inference':'Lokale Modellantwort erzeugen',
 'sandbox_probe':'Grenzen der Testumgebung prüfen',
 'python_unittest':'Unveränderte Tests ausführen',
 'javascript_test':'Unveränderte JavaScript-Tests ausführen',
 'javascript_syntax':'JavaScript vor dem Schreiben auf Syntax prüfen',
 'typescript_build_test':'TypeScript kompilieren und erzeugtes JavaScript testen',
 'typescript_test':'TypeScript getrennt parsen und unveränderte Tests ausführen',
 'typescript_syntax':'TypeScript vor dem Schreiben parsen und auf Syntax prüfen',
 'write_copy':'Freigegebene Projektkopie ändern',
}
CHECKPOINT_LABELS={
 'step_completed':'Arbeitsschritt gespeichert',
 'tests_finished':'Testbericht gespeichert',
 'paused':'Pause gespeichert',
 'completed':'Auftrag beendet',
 'failed':'Fehlerstand gespeichert',
 'budget_exceeded':'Zwischenstand bei erreichtem Limit',
 'cancelled':'Abbruchstand gespeichert',
 'interrupted':'Unterbrochener Stand gespeichert',
 'copy_reset':'Rücknahme in der Kopie gespeichert',
}


def progress(engine,run,plan,queue_position):
 rows=engine.store.db.execute("SELECT data FROM entities WHERE kind='tool_call' AND json_extract(data,'$.run_id')=? ORDER BY rowid DESC LIMIT 21",(run['id'],)).fetchall()
 calls=[json.loads(r['data']) for r in rows]
 actions=[{k:c[k] for k in ('id','kind','state','path','created_at','finished_at') if k in c} for c in calls[:20]]
 for action in actions:action['label']=TOOL_LABELS.get(action['kind'],'Aufgezeichnete Werkzeugaktion')
 current=next((a for a in actions if a['state']=='started'),None)
 completed=sum(s['state']=='completed' for s in run['steps'])
 state=run['state'];coding=bool(plan.get('coding'))
 headings={
  'awaiting_approval':'Deine Freigabe fehlt', 'queued':'In der Warteschlange',
  'running':current['label'] if current else 'Arbeitsschritt vorbereiten',
  'pausing':'Pause nach dem aktuellen Schritt angefordert',
  'paused':'Pausiert – Zwischenstände bleiben erhalten', 'cancelling':'Abbruch wird verarbeitet',
  'cancelled':'Abgebrochen – Ergebnisse bleiben erhalten',
  'completed':'Planschritte bearbeitet', 'failed':'Auftrag benötigt deine Entscheidung',
  'budget_exceeded':'Ausführungslimit erreicht', 'interrupted':'Ausführung unterbrochen',
 }
 detail={
  'awaiting_approval':'Prüfe Modell, Dateien, Rechte und Budget. Erst die Freigabe startet die Ausführung.',
  'queued':('Ein anderer geplanter Auftrag läuft.' if engine.active and engine.active!=run['id'] else 'Chat, Demo-Code oder ein anderer lokaler Auftrag belegt die gemeinsame Ausführung.' if engine.queue_blocked else 'Wartet auf den nächsten freien Ausführungsplatz.'),
  'running':'Nur Aktionen aus dem freigegebenen Plan werden ausgeführt. Es wird keine Fertigstellungszeit geschätzt.',
  'pausing':'Der laufende Schritt wird beendet. Ein Coding-Schritt umfasst gegebenenfalls mehrere Reparaturversuche und Tests.',
  'paused':'Fortsetzung zuerst prüfen und erneut freigeben. Bereits abgeschlossene Schritte werden dabei nicht wiederholt.',
  'cancelling':'Zugeordnete Prozesse werden beendet; dies ist noch keine bestätigte Beendigung.',
  'cancelled':'Teilantworten und Änderungen zuerst prüfen. Ein neuer Versuch braucht einen neuen Plan.',
  'completed':('Testberichte und Diff prüfen. Modellabschluss und bestandene Tests belegen nicht das gesamte Auftragsziel.' if coding else 'Antworten und Quellen prüfen. Es wurde keine unabhängige Zielprüfung durchgeführt.'),
  'failed':('Zuerst Testberichte und Änderungen prüfen. Neu planen verwendet den aktuellen Stand der Kopie; kein automatischer weiterer Versuch.' if coding else 'Den gespeicherten Fehler und die Teilantworten prüfen; anschließend den Auftrag bei Bedarf kleiner neu planen.'),
  'budget_exceeded':'Zeit-, Werkzeug- oder Ausgabelimit hat den Lauf beendet. Zwischenstand prüfen und bei Bedarf einen kleineren Auftrag neu planen.',
  'interrupted':'Kein automatischer Neustart. Gespeicherte Ergebnisse und Dateien prüfen, bevor ein neuer Plan gestartet wird.',
 }
 terminal=state in {'completed','failed','cancelled','budget_exceeded','interrupted'}
 archived=run['is_archived'] or run['conversation_is_archived']
 return dict(headline=headings.get(state,'Status prüfen'),detail=detail.get(state,'Gespeicherten Verlauf prüfen.'),
  completed_steps=completed,total_steps=len(run['steps']),current_step=run.get('current_step'),
  current_action=current if state in {'running','pausing','cancelling'} else None,
  actions=actions,has_more_actions=len(calls)>20,
  checkpoints=run.get('checkpoints',[]),
  can_replan=terminal and not archived,can_review=coding and terminal and not archived,
  waiting_for_execution=state=='queued')
