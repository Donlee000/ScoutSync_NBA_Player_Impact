USE [ScoutSync_NBA_2025_26];
SET NOCOUNT ON;

-- ScoutSync | NBA Player Impact by Plus-Minus | 2025–26 Regular Season
-- Rerunnable in the same SSMS tab. Only temporary tables are created.

DROP TABLE IF EXISTS #observations, #correlations, #leaders, #season, #games;

-- One row per player appearance. Exclude DNPs and postseason games.
SELECT
    game_id, game_date, player_id, player, team, opponent,
    LOWER(TRIM(home_away)) AS venue,
    minutes, plus_minus, pts, ast, trb, stl, blk, tov,
    fgm, fga, fg3m, fg3a
INTO #games
FROM dbo.nba_player_game_stats_clean
WHERE season_type = 'Regular Season'
  AND game_date >= '20250701'
  AND game_date <  '20260701'
  AND did_not_play = 0
  AND player_id IS NOT NULL;

IF NOT EXISTS (SELECT 1 FROM #games)
    THROW 50001, 'No regular-season appearances matched. Check game_date and season_type.', 1;

IF EXISTS (SELECT 1 FROM #games WHERE plus_minus IS NULL)
    THROW 50002, 'A played game has missing plus_minus. Check that row before ranking.', 1;

-- Protect totals against double-counting the same player in the same game.
CREATE UNIQUE CLUSTERED INDEX ix_games ON #games (player_id, game_id);

SELECT
    player_id,
    MAX(player) AS player,
    COUNT(*) AS games,
    SUM(plus_minus) AS total_pm,
    AVG(1.0 * plus_minus) AS pm_pg,
    SUM(CASE WHEN plus_minus > 0 THEN 1 ELSE 0 END) AS positive_games,
    SUM(CASE WHEN plus_minus >= 10 THEN 1 ELSE 0 END) AS plus10_games,
    MAX(plus_minus) AS best_game_pm,
    SUM(minutes) AS recorded_minutes,
    COUNT(minutes) AS games_with_minutes,
    SUM(CASE WHEN minutes IS NOT NULL THEN plus_minus END) AS pm_with_minutes,
    AVG(1.0 * pts) AS points_pg,
    AVG(1.0 * ast) AS assists_pg,
    AVG(1.0 * trb) AS rebounds_pg,
    AVG(1.0 * stl) AS steals_pg,
    AVG(1.0 * blk) AS blocks_pg,
    AVG(1.0 * tov) AS turnovers_pg,
    SUM(ast) AS assists,
    SUM(tov) AS turnovers,
    SUM(fgm - fg3m) AS two_made,
    SUM(fga - fg3a) AS two_attempted,
    SUM(fg3m) AS three_made,
    SUM(fg3a) AS three_attempted
INTO #season
FROM #games
GROUP BY player_id
HAVING COUNT(*) >= 50;

-- Keep every season leader if the highest total is tied.
SELECT *
INTO #leaders
FROM #season
WHERE total_pm = (SELECT MAX(total_pm) FROM #season);


-- 01. Highest total regular-season plus-minus
SELECT player, games, total_pm AS total_plus_minus,
       ROUND(pm_pg, 2) AS plus_minus_per_game
FROM #leaders
ORDER BY player;


-- 02. How often did OKC outscore its opponent during Shai's minutes?
-- Count positive, even and negative appearances separately.
SELECT MAX(player) AS player, team, COUNT(*) AS okc_games,
       SUM(CASE WHEN plus_minus > 0 THEN 1 ELSE 0 END) AS positive_games,
       SUM(CASE WHEN plus_minus = 0 THEN 1 ELSE 0 END) AS even_games,
       SUM(CASE WHEN plus_minus < 0 THEN 1 ELSE 0 END) AS negative_games,
       CAST(100.0 * SUM(CASE WHEN plus_minus > 0 THEN 1 ELSE 0 END)
            / COUNT(*) AS decimal(6,2)) AS pct_games_positive
FROM #games
WHERE player = N'Shai Gilgeous-Alexander' AND team = 'OKC'
GROUP BY player_id, team;


-- 03. Shai's plus-minus per 36 minutes
-- The numerator and denominator cover the same appearances.
SELECT player, games, games_with_minutes,
       ROUND(recorded_minutes, 1) AS recorded_minutes,
       pm_with_minutes AS plus_minus_in_those_games,
       ROUND(36.0 * pm_with_minutes / NULLIF(recorded_minutes, 0), 2) AS pm_per_36
FROM #season
WHERE player = N'Shai Gilgeous-Alexander';


-- Shared calculation for Q4 and Q5: Pearson correlation across players.
-- Each qualifying player contributes one observation per metric.
SELECT s.player_id, v.analysis, v.metric, v.x, CAST(s.pm_pg AS float) AS y
INTO #observations
FROM #season AS s
CROSS APPLY (VALUES
    ('box', 'Points per game',    CAST(s.points_pg AS float)),
    ('box', 'Assists per game',   CAST(s.assists_pg AS float)),
    ('box', 'Rebounds per game',  CAST(s.rebounds_pg AS float)),
    ('box', 'Steals per game',    CAST(s.steals_pg AS float)),
    ('box', 'Blocks per game',    CAST(s.blocks_pg AS float)),
    ('box', 'Turnovers per game', CAST(s.turnovers_pg AS float)),
    ('shot', '2PT accuracy', CAST(s.two_made AS float) / NULLIF(s.two_attempted, 0)),
    ('shot', '3PT accuracy', CAST(s.three_made AS float) / NULLIF(s.three_attempted, 0))
) AS v(analysis, metric, x)
WHERE v.x IS NOT NULL
  AND (v.analysis = 'box'
       OR (s.two_attempted > 0 AND s.three_attempted > 0
           AND s.two_made IS NOT NULL AND s.three_made IS NOT NULL));

;WITH centered AS (
    SELECT analysis, metric,
           x - AVG(x) OVER (PARTITION BY analysis, metric) AS dx,
           y - AVG(y) OVER (PARTITION BY analysis, metric) AS dy
    FROM #observations
)
SELECT analysis, metric, COUNT(*) AS players,
       SUM(dx * dy) /
       NULLIF(SQRT(SUM(dx * dx)) * SQRT(SUM(dy * dy)), 0) AS pearson_r
INTO #correlations
FROM centered
GROUP BY analysis, metric;


-- 04. Which box-score average tracked plus-minus per game most closely?
-- First row = strongest relationship. The sign gives its direction.
SELECT metric, players, ROUND(pearson_r, 3) AS pearson_r
FROM #correlations
WHERE analysis = 'box'
ORDER BY ABS(pearson_r) DESC, metric;


-- 05. Was 2PT or 3PT accuracy more closely related to plus-minus per game?
-- Both rows use the same players. Accuracy = season makes / season attempts.
SELECT metric, players, ROUND(pearson_r, 3) AS pearson_r
FROM #correlations
WHERE analysis = 'shot'
ORDER BY ABS(pearson_r) DESC, metric;


-- 06. Most assists per turnover, with both per-game averages for context
-- Zero turnovers gives an undefined ratio.
SELECT TOP (20) player, games, assists, turnovers,
       ROUND(assists_pg, 2) AS assists_per_game,
       ROUND(turnovers_pg, 2) AS turnovers_per_game,
       ROUND(1.0 * assists / NULLIF(turnovers, 0), 2) AS assists_per_turnover
FROM #season
WHERE turnovers > 0 AND assists > turnovers
ORDER BY 1.0 * assists / NULLIF(turnovers, 0) DESC, assists_pg DESC, player_id;


-- 07. Highest percentage of games with positive plus-minus
SELECT TOP (20) player, games, positive_games,
       CAST(100.0 * positive_games / games AS decimal(6,2)) AS pct_games_positive,
       total_pm
FROM #season
ORDER BY 1.0 * positive_games / games DESC, games DESC, player_id;


-- 08. Highest plus-minus per game
SELECT TOP (20) player, games, total_pm, ROUND(pm_pg, 2) AS plus_minus_per_game
FROM #season
ORDER BY pm_pg DESC, total_pm DESC, player_id;


-- 09. Highest plus-minus per 36 minutes with 1,000+ recorded minutes
SELECT TOP (20) player, games, games_with_minutes,
       ROUND(recorded_minutes, 1) AS recorded_minutes,
       ROUND(36.0 * pm_with_minutes / NULLIF(recorded_minutes, 0), 2) AS pm_per_36
FROM #season
WHERE recorded_minutes >= 1000
ORDER BY 36.0 * pm_with_minutes / NULLIF(recorded_minutes, 0) DESC, player_id;


-- 10. Strongest margins both at home and away
-- Rank by the lower average so one strong venue cannot hide a weak one.
;WITH splits AS (
    SELECT s.player_id, s.player,
           COUNT(CASE WHEN g.venue = 'home' THEN 1 END) AS home_games,
           COUNT(CASE WHEN g.venue = 'away' THEN 1 END) AS away_games,
           AVG(CASE WHEN g.venue = 'home' THEN 1.0 * g.plus_minus END) AS home_pm,
           AVG(CASE WHEN g.venue = 'away' THEN 1.0 * g.plus_minus END) AS away_pm
    FROM #games AS g
    JOIN #season AS s ON s.player_id = g.player_id
    GROUP BY s.player_id, s.player
)
SELECT TOP (20) player, home_games, away_games,
       ROUND(home_pm, 2) AS home_pm_per_game,
       ROUND(away_pm, 2) AS away_pm_per_game
FROM splits
WHERE home_games > 0 AND away_games > 0
ORDER BY CASE WHEN home_pm < away_pm THEN home_pm ELSE away_pm END DESC, player_id;


-- 11. Months in which the season leader added the most plus-minus
SELECT l.player, CONVERT(char(7), g.game_date, 120) AS season_month,
       COUNT(*) AS games, SUM(g.plus_minus) AS monthly_pm,
       ROUND(AVG(1.0 * g.plus_minus), 2) AS pm_per_game
FROM #games AS g
JOIN #leaders AS l ON l.player_id = g.player_id
GROUP BY l.player_id, l.player, CONVERT(char(7), g.game_date, 120)
ORDER BY l.player, monthly_pm DESC, season_month;


-- 12. Opponents against whom the leader accumulated the largest margin
SELECT l.player, g.opponent, COUNT(*) AS games,
       SUM(g.plus_minus) AS total_pm,
       ROUND(AVG(1.0 * g.plus_minus), 2) AS pm_per_game
FROM #games AS g
JOIN #leaders AS l ON l.player_id = g.player_id
GROUP BY l.player_id, l.player, g.opponent
ORDER BY l.player, total_pm DESC, g.opponent;


-- 13. Highest single-game plus-minus performances
SELECT TOP (20) WITH TIES
       g.player, g.game_date, g.team, g.opponent, g.minutes,
       g.plus_minus, g.pts, g.ast
FROM #games AS g
JOIN #season AS s ON s.player_id = g.player_id
ORDER BY g.plus_minus DESC;


-- 14. Largest combined deficit across negative appearances
SELECT TOP (20) s.player, COUNT(*) AS negative_games,
       SUM(g.plus_minus) AS combined_negative_margin,
       MIN(g.plus_minus) AS worst_game_pm
FROM #games AS g
JOIN #season AS s ON s.player_id = g.player_id
WHERE g.plus_minus < 0
GROUP BY s.player_id, s.player
ORDER BY combined_negative_margin ASC, s.player_id;


-- 15. Longest streak of consecutive positive appearances
-- Zero or negative breaks a streak. A DNP is outside the appearance sequence.
;WITH runs AS (
    SELECT g.player_id, g.game_date, g.plus_minus,
           SUM(CASE WHEN g.plus_minus <= 0 THEN 1 ELSE 0 END) OVER (
               PARTITION BY g.player_id ORDER BY g.game_date, g.game_id
               ROWS UNBOUNDED PRECEDING
           ) AS run_id
    FROM #games AS g
    JOIN #season AS s ON s.player_id = g.player_id
), streaks AS (
    SELECT player_id, MIN(game_date) AS streak_start,
           MAX(game_date) AS streak_end, COUNT(*) AS positive_appearances
    FROM runs
    WHERE plus_minus > 0
    GROUP BY player_id, run_id
)
SELECT TOP (1) WITH TIES
       s.player, r.streak_start, r.streak_end, r.positive_appearances
FROM streaks AS r
JOIN #season AS s ON s.player_id = r.player_id
ORDER BY r.positive_appearances DESC;


-- 16. Season leader's cumulative plus-minus after every appearance
SELECT l.player, g.game_date, g.team, g.opponent, g.plus_minus AS game_pm,
       SUM(g.plus_minus) OVER (
           PARTITION BY g.player_id ORDER BY g.game_date, g.game_id
           ROWS UNBOUNDED PRECEDING
       ) AS cumulative_pm
FROM #games AS g
JOIN #leaders AS l ON l.player_id = g.player_id
ORDER BY l.player, g.game_date, g.game_id;


-- 17. Most games finishing at +10 or better
-- Rank first by number of games. Show the percentage alongside it.
SELECT TOP (20) player, games, plus10_games,
       CAST(100.0 * plus10_games / games AS decimal(6,2)) AS pct_games_plus10
FROM #season
ORDER BY plus10_games DESC, 1.0 * plus10_games / games DESC, player_id;


-- 18. Season rankings after removing each player's best game
-- Subtract exactly one game, even if the player's best mark occurred twice.
SELECT TOP (20) player, games, total_pm, best_game_pm,
       total_pm - best_game_pm AS adjusted_total_pm
FROM #season
ORDER BY adjusted_total_pm DESC, player_id;


-- 19. Team-by-team contribution for players who appeared for multiple teams
;WITH team_totals AS (
    SELECT g.player_id, s.player, g.team, COUNT(*) AS team_games,
           SUM(g.plus_minus) AS team_pm
    FROM #games AS g
    JOIN #season AS s ON s.player_id = g.player_id
    GROUP BY g.player_id, s.player, g.team
), combined AS (
    SELECT *,
           COUNT(*) OVER (PARTITION BY player_id) AS teams_played_for,
           SUM(team_games) OVER (PARTITION BY player_id) AS season_games,
           SUM(team_pm) OVER (PARTITION BY player_id) AS season_pm
    FROM team_totals
)
SELECT player, team, team_games, team_pm, season_games, season_pm
FROM combined
WHERE teams_played_for > 1
ORDER BY season_pm DESC, player_id, team_games DESC, team;


-- 20. Each team's leader in total plus-minus, including joint leaders
-- Eligibility uses season games. The ranking uses only games for that team.
;WITH team_totals AS (
    SELECT g.team, g.player_id, s.player, s.games AS season_games,
           COUNT(*) AS team_games, SUM(g.plus_minus) AS team_pm
    FROM #games AS g
    JOIN #season AS s ON s.player_id = g.player_id
    GROUP BY g.team, g.player_id, s.player, s.games
), ranked AS (
    SELECT *, RANK() OVER (PARTITION BY team ORDER BY team_pm DESC) AS team_rank
    FROM team_totals
)
SELECT team, player, team_games, season_games, team_pm
FROM ranked
WHERE team_rank = 1
ORDER BY team, player;