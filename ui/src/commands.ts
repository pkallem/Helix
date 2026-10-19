/** Commands shown in empty states. One place, so they stay in step with `helix --help`. */
export const CMD = {
  serve: "helix serve",
  scan: "helix scan",
  register: 'helix tx register "Describe the change" --agent agent-1 --write <symbol-id>',
  propose: "helix tx propose <tx-id>",
  verify: "helix verify <tx-a> <tx-b>",
  contracts: "helix tx commit <tx-id>",
  memory: 'helix memory add "Title" "What to remember" --evidence commit:<sha> --symbol <symbol-id>',
};
