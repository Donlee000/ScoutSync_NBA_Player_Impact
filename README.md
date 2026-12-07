# ScoutSync | NBA Plus-Minus, 2025–26

**Oklahoma City outscored its opponents by 788 points with Shai Gilgeous-Alexander on the floor**, the highest player total in the 2025–26 regular season. ScoutSync explores how he built that lead, how often other players finished ahead, and how the picture changes across opponents, venues, and teams.

## What the analysis found

| Finding | Result |
|---|---|
| Season leaderboard | Gilgeous-Alexander finished at **+788**, followed by Chet Holmgren at **+678** and Victor Wembanyama at **+664**. |
| Consistency | Oklahoma City won Gilgeous-Alexander’s minutes in **59 of his 68 appearances (86.8%)**. He averaged **+11.59 per game** and **+12.54 per 36 minutes**. |
| Biggest monthly gain | November contributed **+240** to his season total, just over 30% of his final margin. |
| Sensitivity to one big game | Removing Gilgeous-Alexander’s best game (**+43**) left him at **+745**. He still led when the same rule was applied to every qualifying player. |

## Inside the four-page report

1. **Owning the scoreboard** follows a selected player from his first appearance to his final cumulative margin. The monthly breakdown shows when the lead grew, while the single-game highs reveal how much one performance contributed.
2. **What moves with plus-minus?** compares scoring volume with plus-minus per game across qualifying players. Select a player to see how his points, rebounds, assists, steals, blocks, turnovers, and shooting percentages correlated with his plus-minus across individual games.
3. **The rhythm of a season** represents each appearance as a hexagon. Reading across a player’s games reveals positive streaks, games at +10 or better, and the deficit accumulated in negative appearances.
4. **Thirty teams. Thirty leaders.** identifies each franchise’s plus-minus leader. Choose a team to compare its home and road records and average scoring margins. The page also breaks down Gilgeous-Alexander’s largest opponent margins and shows how a multi-team player’s stints add up.

## Data and method

The analysis uses four datasets covering player game logs, season totals, season statistics, and shooting statistics. Python and pandas in Jupyter were used to explore the data, SQL Server to query the rankings and splits, and Power BI, DAX, and Deneb to build the interactive report.

- **Scope.** Rankings use 2025–26 regular-season appearances. The report applies a 50-appearance minimum where indicated. The per-36 efficiency leaderboard also requires at least 1,000 recorded minutes.
- **Player plus-minus** measures the team’s scoring margin during a player’s minutes. It reflects teammates, opponents, and lineups as well as the player’s own performance.
- **Team home and road margins** use the final score difference for each game. The home-and-road floor is the lower of those two average margins.
- **Franchise leaders** qualify on league-wide appearances. Each franchise receives only the plus-minus a player recorded during his stint with that team.

## View the dashboard

[Explore the interactive ScoutSync NBA dashboard in Power BI](https://app.powerbi.com/view?r=eyJrIjoiZGJlZDkwMDUtODZiOC00MTAwLWFkNTYtNzRjMzA1NjVlOTgwIiwidCI6IjJmYzk3ZGFiLWI2OGYtNDVjNi1iODI4LTJjM2RiYTI5N2I1YSJ9)
