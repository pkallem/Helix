# payrun

Works out weekly pay. Every deduction is a function registered under a name in `payrun/deductions.py`;
`payrun.engine.run` applies them and `payrun.payslip.render` prints the result.
