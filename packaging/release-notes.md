Bug fixes from a full pass over the app:
- Re-rendering a scheduled or posted clip (say, after fixing a caption) no longer pulls it off the schedule or out of Posted. It keeps its slot and its view history.
- A re-render no longer leaves the old video behind in Ready to post when the file name changes, and a cover frame you picked carries over to the new file.
- Rendering a clip while its finished video is open in Review's player no longer fails on Windows.
- Pressing Render clip while something else is running no longer moves a finished clip out of the Library.
- The 2K bin only picks up a capture with the matchup it asked you to record. Before, a capture with just the interview's speaker in it could get used for a different match.
- Schedule tells you when there's no free slot (no posting days set) instead of scheduling a clip with a blank time.
- Small-window fixes: the Make clips progress steps, the Source/Finished switch, the Transcript header, the Error tag on Your interviews and the Lists and logs buttons in Settings no longer get cut off.
