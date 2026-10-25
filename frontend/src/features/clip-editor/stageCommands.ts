/** The React dialog owns its controls while the card/player lifecycle is still
 * handled by legacy.js. This port keeps those operations out of the component. */
export interface StageCommands {
  close(): void
  step(delta: number): void
  release(): void
}

let owner: StageCommands | null = null

export const stageCommands: StageCommands = {
  close: () => owner?.close(),
  step: delta => owner?.step(delta),
  release: () => owner?.release(),
}

export function registerStageCommands(commands: StageCommands): void {
  owner = commands
}
