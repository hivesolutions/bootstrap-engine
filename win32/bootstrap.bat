:: Hive Bootstrap Engine
:: Copyright (c) 2008-2026 Hive Solutions Lda.
::
:: This file is part of Hive Bootstrap Engine.
::
:: Hive Bootstrap Engine is free software: you can redistribute it and/or modify
:: it under the terms of the Apache License as published by the Apache
:: Foundation, either version 2.0 of the License, or (at your option) any
:: later version.
::
:: Hive Bootstrap Engine is distributed in the hope that it will be useful,
:: but WITHOUT ANY WARRANTY; without even the implied warranty of
:: MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
:: Apache License for more details.
::
:: You should have received a copy of the Apache License along with
:: Hive Bootstrap Engine. If not, see <http://www.apache.org/licenses/>.
::
:: __author__    = João Magalhães <joamag@hive.pt>
:: __version__   = 1.0.0
:: __revision__  = $LastChangedRevision$
:: __date__      = $LastChangedDate$
:: __copyright__ = Copyright (c) 2008-2026 Hive Solutions Lda.
:: __license__   = Apache License, Version 2.0

:: turns off the echo and makes the changes to the environment
:: (and directory) local, the delayed expansion is used for the
:: error level of the commands inside the execution block
@echo off
setlocal EnableDelayedExpansion

:: changes to the directory of the script so that
:: it may be run from any directory
cd /d "%~dp0"

:: selects the python interpreter to be used, the one set in
:: the environment or the first one available (py launcher first)
if not defined PYTHON where py >nul 2>nul && set "PYTHON=py -3"
if not defined PYTHON where python >nul 2>nul && set "PYTHON=python"
if not defined PYTHON where python3 >nul 2>nul && set "PYTHON=python3"
if not defined PYTHON (
    echo Python interpreter not found, install it or set PYTHON 1>&2
    exit /b 1
)

:: executes the bootstrap script after the download of the current
:: version, as a single block so that the replacement of this file
:: by the download operation does not affect its execution
(
    %PYTHON% bootstrap.py --download
    %PYTHON% bootstrap.py --bootstrap
    exit /b !ERRORLEVEL!
)
