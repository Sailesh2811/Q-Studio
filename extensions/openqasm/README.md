# OpenQASM

- **Export**: each circuit stage of the open workflow, before or after compiling for a target, as OpenQASM 2 or 3. Every file is read back and checked against the circuit (exact unitary, up to 12 qubits). The report says what is lost: the workflow's structure, classical stages and run-time parameters (OpenQASM holds circuits only) and, for a compiled circuit, the qubit placement. A circuit OpenQASM 2 cannot express (for example control flow) is refused with the reason. Files are saved in the extension's folder.
- **Check**: OpenQASM text read by Qiskit and by MENOS's own OpenQASM 3 reader. When both accept it, the MENOS reading is run and compared with the exact distribution of the Qiskit reading (chi-squared test).

Not available: putting the circuit on the canvas (use the Composer's Import; extensions cannot change the open workflow in this Studio).

Permissions: read the open workflow, compile circuits, run circuits on MENOS.
