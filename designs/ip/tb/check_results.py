import argparse
from xml.etree import ElementTree as ET

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("-i", "--result-fname", default="results.xml")
    args = parser.parse_args()

    result = ET.parse(args.result_fname)
    for testsuite in result.iter("testsuite"):
        for testcase in testsuite.iter("testcase"):
            # cocotb 2.1 reports a test that fails to initialize as "error"
            if testcase.find("failure") is not None or testcase.find("error") is not None:
                raise Exception(f"{testcase.get('name')}: Test Failed.")
    print("PASS")
