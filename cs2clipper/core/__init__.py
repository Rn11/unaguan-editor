"""GUI-freier Kern: Notizen parsen, Videos zuordnen, Clips schneiden.

Keine Qt-Importe hier. Siehe README.md in diesem Ordner.
"""
from .notes import (FEHLER, FREITEXT, HINWEIS, WARNUNG, Clip, Fix, Issue, NotesDoc, VideoGroup,
                    apply_fixes, fmt, parse_file, parse_text, save_lines_with_backup, star_fix, vkey)
from .tools import ToolNotFound, find_tool, probe, probe_duration, require_tool
from .matching import (CHOICE, MANUAL, NAME, NONE, PLAUSIBLE, Candidate, GroupMatch, MatchResult, VideoFile,
                       match, probe_all, scan_videos, suggest_groups_for_video)
from .cutting import (CutJob, CutOptions, CutPlan, CutResult, Skipped, clip_filename, plan, plan_group,
                      run_job, run_jobs)
from .export import write_all

__all__ = [n for n in dir() if not n.startswith("_")]
