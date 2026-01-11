---
trigger: always_on
---

# Agent Rules

1. Please understand the existing code from source file before make any changes (**Don't based on memory**)
2. After update any source file, please review all lines again included comments just in cse missed anything


# Python Guide

1. **Virtual Environment**: All Python execution MUST use the virtual environment located at `.venv` in the project root.
   - Python: `.venv\bin\python`
   - Install packages: `.venv\bin\pip install ...`

# Coding Guide

1. Try make helper function independently and not under other function, so can be re-used later
2. Please don't declare inline import statement, should declare at the top
3. Please declare constants at the top if any
4. Please use logger instead of 'print' and setup the logger in the early main process