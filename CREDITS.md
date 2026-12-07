# Credits

edu4self is small because it stands on other people's work. Thank you.

## Software it builds on

| what | by | used for | license |
|---|---|---|---|
| [`teach` skill](https://github.com/mattpocock/skills) (in `mattpocock-skills`) | Matt Pocock | inspired how edu4self runs a topic: mission, lessons, probes, learning records, glossary. The topic file formats in `plugin/skills/new-topic/FORMATS.md` are adapted from it, with its MIT notice. edu4self does not install or need it | MIT |
| [Claude Code](https://claude.com/claude-code) and its [plugin system](https://code.claude.com/docs/en/plugin-marketplaces) | Anthropic | the tutor, and how the skills are distributed | Anthropic's terms |
| [Puppeteer](https://pptr.dev) | Google and contributors | the browser tests (development only) | Apache-2.0 |
| [KaTeX](https://katex.org) | Khan Academy and contributors | math rendering, with its fonts bundled in `app/static/assets/` | MIT |

## Ideas

- **Learning research.** Robert A. Bjork and Elizabeth L. Bjork (desirable difficulties; storage vs
  retrieval strength), Henry L. Roediger III and Jeffrey D. Karpicke (the testing effect), John Dunlosky
  and colleagues (which study techniques work). See [References](#references).
- **Timeboxing.** Focus blocks are ordinary timeboxing with free lengths. edu4self is not affiliated with,
  associated with, or endorsed by the Pomodoro Technique® or Francesco Cirillo, and does not use those
  marks.
- **[Obsidian](https://obsidian.md).** The vault layout works as an Obsidian vault, and notes can open
  there. Optional; edu4self is not affiliated with Obsidian.
- **[Contributor Covenant](https://www.contributor-covenant.org).** The basis of our code of conduct.

## References

- Bjork, R. A., & Bjork, E. L. (2020). Desirable difficulties in theory and practice. *Journal of Applied
  Research in Memory and Cognition*, 9(4), 475-479.
- Dunlosky, J., Rawson, K. A., Marsh, E. J., Nathan, M. J., & Willingham, D. T. (2013). Improving students'
  learning with effective learning techniques. *Psychological Science in the Public Interest*, 14(1), 4-58.
- Roediger, H. L., & Karpicke, J. D. (2006). Test-enhanced learning. *Psychological Science*, 17(3), 249-255.
- Wittbrodt, M. T., & Millard-Stafford, M. (2018). Dehydration impairs cognitive performance: a
  meta-analysis. *Medicine & Science in Sports & Exercise*, 50(11), 2360-2368. (Why the water rounds exist:
  the effect is small but real, and largest for attention.)
- Cirillo, F. Pomodoro® trademark guidelines. <https://www.pomodorotechnique.com/pomodoro-trademark-guidelines/>

## People

edu4self was built by [chillax97](https://github.com/chillax97) with Claude (Anthropic), from a personal
learning setup used daily before it was opened up. Contributors are listed in the git history.
