import { describe, expect, it } from "vitest";
import {
  nextAction,
  openLessonForSkill,
  pickFromQueue,
  pickNextTask,
  unlockedLine,
  unprovenPrompt,
  unprovenStatus,
  waitingLine,
} from "./readiness";
import type { GraphData, QueueTask, TaskReadiness, Topic, TopicProjection } from "./types";

function task(id: string, title = id, status: QueueTask["status"] = "todo"): QueueTask {
  return { id, kind: "lesson", status, title };
}

function topic(id: string, queue: QueueTask[]): Topic {
  return { id, title: id, path: id, color: "#000", milestones: [], queue };
}

function readiness(ready: boolean, needs: string[] = []): TaskReadiness {
  return { passed: false, grade: null, needs, ready };
}

function projection(tasks: Record<string, TaskReadiness>, unproven: string[] = []): TopicProjection {
  return { skills: {}, regions: {}, tasks, unproven };
}

function graph(skillTasks: Record<string, string[]>, names: Record<string, string> = {}): GraphData {
  const skills: GraphData["skills"] = {};
  for (const [id, title] of Object.entries(names)) {
    skills[id] = { id, name: title, can: "", region: "A", requires: [], retired: false };
  }
  return { regions: [], skills, skill_tasks: skillTasks };
}

describe("pickNextTask", () => {
  it("skips a not-ready todo and picks the next ready one", () => {
    const topics = [topic("alpha", [task("lesson-07a"), task("lesson-06")])];
    const progress = {
      alpha: projection({
        "lesson-07a": readiness(false, ["retrieval"]),
        "lesson-06": readiness(true),
      }),
    };
    const pick = pickNextTask(topics, progress);
    expect(pick?.kind).toBe("ready");
    expect(pick?.task.id).toBe("lesson-06");
  });

  it("prefers the preferred topic first", () => {
    const topics = [topic("alpha", [task("a-1")]), topic("beta", [task("b-1")])];
    const pick = pickNextTask(topics, {});
    expect(pick?.task.id).toBe("a-1");
    const preferred = pickNextTask(topics, {}, "beta");
    expect(preferred?.task.id).toBe("b-1");
  });

  it("returns the first waiting todo with its needs when nothing is ready", () => {
    const topics = [topic("alpha", [task("lesson-07a"), task("lesson-08")])];
    const progress = {
      alpha: projection({
        "lesson-07a": readiness(false, ["retrieval", "spacing"]),
        "lesson-08": readiness(false, ["retrieval"]),
      }),
    };
    const pick = pickNextTask(topics, progress);
    expect(pick).toEqual({
      kind: "waiting",
      topicId: "alpha",
      task: topics[0]!.queue[0]!,
      needs: ["retrieval", "spacing"],
    });
  });

  it("counts a task with no progress entry as ready", () => {
    const topics = [topic("alpha", [task("lesson-01")])];
    const pick = pickNextTask(topics, {});
    expect(pick?.kind).toBe("ready");
    expect(pick?.task.id).toBe("lesson-01");
  });

  it("skips done and locked tasks and the excluded task", () => {
    const topics = [
      topic("alpha", [task("done-1", "Done", "done"), task("here"), task("next")]),
    ];
    const pick = pickNextTask(topics, {}, null, "here");
    expect(pick?.task.id).toBe("next");
  });
});

describe("openLessonForSkill", () => {
  it("finds the first non-locked queue task that teaches the skill", () => {
    const topics = [
      topic("alpha", [task("lesson-06"), task("lesson-07a"), task("locked", "Locked", "locked")]),
      topic("beta", [task("beta-01")]),
    ];
    const graphs = {
      alpha: graph({ retrieval: ["lesson-06", "lesson-07a"] }, { retrieval: "Retrieval strength" }),
      beta: graph({}),
    };
    expect(openLessonForSkill(topics, graphs, "retrieval")?.id).toBe("lesson-06");
    expect(openLessonForSkill(topics, graphs, "retrieval", "beta")?.id).toBe("lesson-06");
    expect(openLessonForSkill(topics, graphs, "missing")).toBeNull();
  });

  it("skips a locked lesson that teaches the skill", () => {
    const topics = [topic("alpha", [task("locked", "Locked", "locked"), task("lesson-06")])];
    const graphs = { alpha: graph({ retrieval: ["locked", "lesson-06"] }) };
    expect(openLessonForSkill(topics, graphs, "retrieval")?.id).toBe("lesson-06");
  });

  it("skips a held lesson that teaches the skill", () => {
    const topics = [
      topic("alpha", [
        { ...task("held"), held: { problems: [] } },
        task("lesson-06"),
      ]),
    ];
    const graphs = { alpha: graph({ retrieval: ["held", "lesson-06"] }) };
    expect(openLessonForSkill(topics, graphs, "retrieval")?.id).toBe("lesson-06");
  });
});

describe("nextAction", () => {
  it("describes a ready task without a waiting line", () => {
    const topics = [topic("alpha", [task("lesson-06", "Lesson 06")])];
    const action = nextAction(
      { kind: "ready", topicId: "alpha", task: topics[0]!.queue[0]! },
      topics,
      {},
    );
    expect(action).toEqual({
      taskId: "lesson-06",
      title: "Lesson 06",
      waiting: null,
      open: null,
    });
  });

  it("names the first missing skill and its open lesson", () => {
    const topics = [
      topic("alpha", [task("lesson-07a", "Lesson 07a"), task("lesson-06", "Lesson 06")]),
    ];
    const graphs = {
      alpha: graph(
        { retrieval: ["lesson-06"] },
        { retrieval: "Retrieval strength" },
      ),
    };
    const action = nextAction(
      {
        kind: "waiting",
        topicId: "alpha",
        task: topics[0]!.queue[0]!,
        needs: ["retrieval"],
      },
      topics,
      graphs,
    );
    expect(action?.waiting?.skillName).toBe("Retrieval strength");
    expect(action?.open).toEqual({ id: "lesson-06", title: "Lesson 06" });
    expect(waitingLine(action!.title, action!.waiting!.skillName)).toBe(
      "Next: Lesson 07a waits on Retrieval strength.",
    );
  });
});

describe("held back tasks", () => {
  it("skips a held todo and picks the next one", () => {
    const held: QueueTask = { ...task("held-1"), held: { problems: ["no key"] } };
    const topics = [topic("alpha", [held, task("open-1")])];
    const pick = pickNextTask(topics, {});
    expect(pick?.task.id).toBe("open-1");
  });

  it("skips a held task in a queue pick", () => {
    const held: QueueTask = { ...task("held-1"), held: { problems: [] } };
    const pick = pickFromQueue("alpha", [held, task("open-1")], {});
    expect(pick?.task.id).toBe("open-1");
  });

  it("returns null when every todo is held", () => {
    const topics = [topic("alpha", [{ ...task("held-1"), held: { problems: [] } }])];
    expect(pickNextTask(topics, {})).toBeNull();
  });
});

describe("unlocked", () => {
  it("carries the unlocked names into the next action", () => {
    const unlocked: QueueTask = { ...task("lesson-07"), unlocked: ["Retrieval strength"] };
    const topics = [topic("alpha", [unlocked])];
    const action = nextAction(
      { kind: "ready", topicId: "alpha", task: unlocked },
      topics,
      {},
    );
    expect(action?.unlocked).toEqual(["Retrieval strength"]);
    expect(unlockedLine(action!.unlocked!)).toBe(
      "Unlocked because you proved Retrieval strength.",
    );
  });

  it("joins more than three names and counts the rest", () => {
    expect(
      unlockedLine(["Retrieval strength", "Spacing", "Interleaving", "Feedback"]),
    ).toBe("Unlocked because you proved Retrieval strength, Spacing, Interleaving and 1 more.");
  });
});

describe("status text", () => {
  it("is empty with no unproven skills", () => {
    expect(unprovenStatus([])).toBe("");
    expect(unprovenPrompt([])).toBe("");
  });

  it("names one skill and when it comes back", () => {
    expect(unprovenStatus(["Retrieval strength"])).toBe(
      "Not checked from memory yet: Retrieval strength. It comes back in your next warm-up.",
    );
  });

  it("lists the first three names and counts the rest", () => {
    expect(unprovenStatus(["Retrieval strength", "Spacing", "Interleaving", "Feedback"])).toBe(
      "Not checked from memory yet: Retrieval strength, Spacing, Interleaving and 1 more. It comes back in your next warm-up.",
    );
  });

  it("names every lesson skill in the failed panel", () => {
    expect(unprovenPrompt(["Retrieval strength", "Spacing"])).toBe(
      "Not checked from memory yet: Retrieval strength, Spacing.",
    );
  });
});
