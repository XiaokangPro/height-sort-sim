PROGRAM HeightSort
VAR_INPUT
  height_high : BOOL;
  loading_complete : BOOL;
  robot_ready : BOOL;
  robot_done : BOOL;
  target_reached : BOOL;
END_VAR
VAR_OUTPUT
  sort_left : BOOL;
  sort_right : BOOL;
  start_robot : BOOL;
  cycle_complete : BOOL;
  program_no : INT;
END_VAR
VAR
  decision_active : BOOL;
END_VAR

IF R_TRIG(loading_complete) AND robot_ready THEN
  IF height_high THEN
    program_no := 1;
    sort_right := TRUE;
    sort_left := FALSE;
  ELSE
    program_no := 2;
    sort_left := TRUE;
    sort_right := FALSE;
  END_IF;
  SET start_robot;
  SET decision_active;
END_IF;

IF decision_active AND robot_done AND target_reached THEN
  SET cycle_complete;
  RESET start_robot;
  RESET decision_active;
END_IF;
END_PROGRAM

