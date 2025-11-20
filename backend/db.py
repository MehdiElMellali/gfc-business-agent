import pyodbc

CONNECTION_STRING = "Driver={ODBC Driver 17 for SQL Server};Server=(LocalDb)\\MSSQLLocalDB;Database=GFCPOS;Trusted_Connection=yes;"

def get_connection():
    conn = pyodbc.connect(CONNECTION_STRING)
    return conn
