"""Which language the agents write in.

The interface itself is English (UI labels, node names, statuses). What the agents
write for the user follows the question: a question in Azerbaijani gets its plan,
SQL explanations and answer in Azerbaijani. Identifiers never change language:
view and column names, SQL, metric names and JSON keys stay as they are.
"""

ANSWER_IN_QUESTION_LANGUAGE = """Language: write every text meant for the user in the language of the user's
question (for example Azerbaijani, Turkish, Russian or English). Keep view names,
column names, SQL, metric names and numbers exactly as they are.
"""

FOLLOW_PLAN_LANGUAGE = """Language: write purpose and approach in the language of the analysis plan. Keep
view names, column names, SQL and result column names in English snake_case.
"""
