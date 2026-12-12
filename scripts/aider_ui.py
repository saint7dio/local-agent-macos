"""Lock a complete UI turn, including all reflections and automatic tests."""
from importlib.metadata import version
import streamlit as st
from aider import gui
from coordination import BusyError, ui_turn

if version("aider-chat") != "0.86.0":
    st.error("Nicht unterstützte Aider-Version. Der Adapter muss geprüft werden.")
    st.stop()

# Streamlit reexecutes this file; keep the original class rather than subclassing
# yesterday's wrapper on every rerun.
if not hasattr(gui, "_local_agent_original_gui"):
    gui._local_agent_original_gui = gui.GUI


class GuardedGUI(gui._local_agent_original_gui):
    def process_chat(self):
        try:
            with ui_turn():
                super().process_chat()
        except BusyError:
            self.state.prompt = None
            self.info("Ein Hintergrundauftrag läuft. Bitte die Nachricht anschließend erneut senden.")
            st.rerun()


gui.GUI = GuardedGUI
gui.gui_main()
