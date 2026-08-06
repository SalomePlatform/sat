# SAT -  SALOME Builder Tool

SAT is a tool developed in the Python language, that aims to provide a universal and unified approach for the preparation, compilation and packaging of the different components of the SALOME platform.

To configure and build SALOME with SAT, follow closely the recipe described at this [link](https://github.com/SalomePlatform/.github/wiki).

## Testing SAT

Run SAT tests with the following commands:

```shell
pip install -r requirements.txt
python -m unittest test/test_*.py
```

To measure code coverage, run instead:

```shell
pip install -r requirements.txt
coverage run -m unittest test/test_*.py
coverage html
firefox htmlcov/index.html
```

Included files are defined in the `.coveragerc` file.
