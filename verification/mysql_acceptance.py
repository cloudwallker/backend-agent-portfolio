"""Initialize a private MySQL 8.4 instance and run the reconciliation HTTP suite."""

import argparse
import os
import secrets
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from acceptance import recon
from runtime import free_port


@contextmanager
def private_mysql(bin_dir):
    """Yield the temp folder, JDBC environment and a query function for this disposable server."""
    suffix = ".exe" if os.name == "nt" else ""
    server = (bin_dir / ("mysqld" + suffix)).resolve(strict=True)
    admin = (bin_dir / ("mysqladmin" + suffix)).resolve(strict=True)
    port = free_port()
    password = secrets.token_hex(24)
    with tempfile.TemporaryDirectory(prefix="recon-mysql-") as directory:
        temp = Path(directory)
        data = temp / "data"
        # Pass an ASCII argv[0] and relative basedir. Windows MySQL 8.4.0
        # otherwise truncates a non-ASCII installation path in its option parser.
        command = [server.name, "--no-defaults", "--basedir=..", f"--datadir={data}"]
        server_options = {"executable": str(server), "cwd": str(server.parent)}
        # Initialization runs with networking disabled. Set private credentials at first server start.
        subprocess.run([*command, "--initialize-insecure"], check=True, timeout=180, **server_options)
        init = temp / "init.sql"
        init.write_text(
            f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{secrets.token_hex(24)}';\n"
            "CREATE DATABASE recon_acceptance CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_as_cs;\n"
            f"CREATE USER 'desk'@'127.0.0.1' IDENTIFIED BY '{password}';\n"
            "GRANT ALL ON recon_acceptance.* TO 'desk'@'127.0.0.1';\n"
            f"CREATE USER 'runner'@'127.0.0.1' IDENTIFIED BY '{password}';\n"
            "GRANT SHUTDOWN ON *.* TO 'runner'@'127.0.0.1';\n", encoding="ascii")
        process = subprocess.Popen([*command, f"--port={port}", "--bind-address=127.0.0.1",
                                    "--mysqlx=OFF", "--skip-name-resolve", f"--init-file={init}",
                                    "--innodb-buffer-pool-size=64M"], **server_options)
        client = [admin.name, "--no-defaults", "--protocol=tcp", "--host=127.0.0.1",
                  f"--port={port}", "--user=runner", "--connect-timeout=2"]
        client_options = {"env": {**os.environ, "MYSQL_PWD": password},
                          "executable": str(admin), "cwd": str(admin.parent)}
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"MySQL exited with {process.returncode}. See its temporary server log.")
                # 'status' requires successful authentication, unlike mysqladmin ping.
                if subprocess.run([*client, "status"], **client_options,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                    break
                time.sleep(0.3)
            else:
                raise TimeoutError("MySQL 8.4 readiness timed out")
            init.unlink()
            env = {
                "SPRING_PROFILES_ACTIVE": "mysql",
                "SPRING_DATASOURCE_URL": f"jdbc:mysql://127.0.0.1:{port}/recon_acceptance?"
                                         "sslMode=DISABLED&allowPublicKeyRetrieval=true&connectionTimeZone=UTC&"
                                         "forceConnectionTimeZoneToSession=true",
                "SPRING_DATASOURCE_USERNAME": "desk", "SPRING_DATASOURCE_PASSWORD": password,
            }

            def query(sql):
                mysql = server.parent / ("mysql" + suffix)
                args = [mysql.name, "--no-defaults", "--protocol=tcp", "--host=127.0.0.1", f"--port={port}",
                        "--user=desk", "--database=recon_acceptance", "--batch", "--skip-column-names",
                        "--execute", sql]
                result = subprocess.run(args, executable=str(mysql), cwd=str(mysql.parent),
                    env={**os.environ, "MYSQL_PWD": password}, capture_output=True, text=True, check=True, timeout=20)
                return result.stdout.strip()

            yield temp, env, query
        finally:
            if process.poll() is None:
                try:
                    subprocess.run([*client, "shutdown"], **client_options, timeout=15, check=True,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    process.wait(timeout=15)
                except (subprocess.TimeoutExpired, subprocess.CalledProcessError):
                    process.terminate()
                    process.wait(timeout=15)


def verify(bin_dir, legacy_jar=None):
    with private_mysql(bin_dir) as (temp, env, _):
        recon(temp, env, legacy_jar=legacy_jar)
        print("PASS MySQL: private instance, InnoDB-backed HTTP flow and app restart")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-bin", required=True, type=Path, help="MySQL 8.4 bin directory")
    parser.add_argument("--legacy-jar", type=Path, help="可选，上版 JAR，用于验收 InnoDB 旧库迁移")
    args = parser.parse_args()
    verify(args.mysql_bin, args.legacy_jar.resolve(strict=True) if args.legacy_jar else None)
