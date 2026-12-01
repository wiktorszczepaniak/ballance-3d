# Ballance Together

## First milestone
- Use upstream Virtools graph runtime and Rapier. Keep original assets on each player's computer.
- Build: `npm ci` then `npm run build:rapier`. Start: `node scripts/together-server.mjs`.
- Verify original campaign, checkpoints, all three ball types, camera, audio and menu before release.

## Next: ghost co-op
- Room codes, 2–8 players, shared level and start, independent local physics and checkpoint state.
- WebSocket snapshots: position, quaternion, ball type, run status; interpolate remote ghosts; no collision bodies.
- Server validates room membership, snapshot bounds and rate. Reconnection, level completion and shared progression.

## Next: procedural levels
- Seeded graph of modular tracks with validated entry/exit sockets, clearance, slopes and ball-type requirements.
- Use supported original-runtime constructs or separate procedural scene mode; never generate impossible arbitrary geometry.
- Reachability validation, difficulty budget, checkpoint spacing, fallback after failed generation, reproducible seeds and playtests.
