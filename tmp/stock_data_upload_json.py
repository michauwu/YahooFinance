'''
Flow:
+ read config
    - mysql connector

+ Loop over files


'''

import os
import configparser
import locale
# import yfinance as yf
import logging
from datetime import datetime
import json
import mysql.connector
import re


from package.fuctions import *

#!!!!!!! It has to be changed to one upload per one ticker
# 1. upload_ticker_to_DB
# 2. fix_ticker_NaN - this is required to handle Infinty and  NaN values in
# def upload_file_to_DB(data_input_file,fields_to_keep_file,cursor):
def upload_ticker_to_DB(ticekr,fields_to_keep,date_str,cursor):
    data = ticekr
    columns = ', '.join(data.keys())
    placeholders = ', '.join(['%s' for _ in data.values()])
    # adding SNPST_DT
    columns = 'SNPST_DT, ' + columns
    placeholders = "'"+date_str+"'"+', ' + placeholders
    values = tuple([None if v is None else v for v in data.values()])
    sql = f'INSERT INTO stock_info ({columns}) VALUES ({placeholders})'
    cursor.execute(sql,values)

def fix_ticker_values(ticker,fields_to_keep,fields_to_fix,logger):
    db_dictionary_template = {k: None for k in fields_to_keep}
    # performing 'inner join' on fileds to keep and fields in current record from json file
    db_dictionary = {k: ticker[k] if k in ticker else v for k, v in db_dictionary_template.items()}

    for k, v in db_dictionary.items():

        if k in fields_to_fix and k in ticker.keys():
            # it is nested because if key is not in response it will break a loop


            if ticker[k] == 'Infinity' or ticker[k] == 'NaN' or ticker[k] >1000000000:
                logger.debug(f'Fixing attribute {str(k)} for {ticker["symbol"]}' )
                logger.debug('==============BEFORE ==============')
                pretty = json.dumps(ticker, indent=4)
                logger.debug(pretty)
                db_dictionary[k] = None
                logger.debug('==============AFTER ==============')
                pretty = json.dumps(db_dictionary, indent=4)
                logger.debug(pretty)
                logger.debug('==============END ==============')

            else:
                logger.debug(f'Not fixing :  {str(k)} ' )
                db_dictionary[k] = v

        else:
            db_dictionary[k] = v


    return db_dictionary

def main():
    #################################################
    # CONFIG
    config = configparser.ConfigParser()
    # Logger config
    script_path = os.path.abspath(__file__)
    script_dir = os.path.dirname(script_path)
    log_dir = os.path.join(script_dir, "log","stock_info")

    config.read(os.path.join(script_dir, 'config', 'config.ini'))
    config.sections()

    #-----------------------
    # Setup logger
    log_level_str = config.get('GENERAL', 'log_level')
    log_level = getattr(logging, log_level_str.upper(), logging.INFO)

    logger = setup_logger('stock_info', log_dir,p_log_to_console=True,p_console_log_level=log_level)
    start_time = datetime.now()
    logger.info(f"Start time: {start_time.strftime('%Y-%m-%d %H:%M:%S')}")

    db_server = config.get('GENERAL', 'db_server')

    if db_server == 'MySQL_local':
        db_host_name = config.get('MySQL_local', 'host')
        db_schema_name = config.get('MySQL_local', 'database')
        db_user_name = config.get('MySQL_local', 'username')
        db_password = config.get('MySQL_local', 'password')
    else:
        db_host_name = config.get('MySQL_RPI', 'host')
        db_schema_name = config.get('MySQL_RPI', 'database')
        db_user_name = config.get('MySQL_RPI', 'username')
        db_password = config.get('MySQL_RPI', 'password')
    #################################################

    logger.info(f"Connecting to host:{db_host_name} (schema:{db_schema_name})")
    mydb = mysql.connector.connect(
        host=db_host_name,
        user=db_user_name,
        password=db_password,
        database=db_schema_name
    )
    mycursor = mydb.cursor()

    #################################################
    # Run
    # Read json file
    data_input_file= os.path.join("data","stock_info",'yf_tickers_stock_20260508.json')
    fields_to_keep_file=os.path.join("config","fields_to_keep.txt")

    # set date based on filename

    file_data=(re.search(r'\d{8}', data_input_file)).group()
    date_object = datetime.strptime(file_data, '%Y%m%d')
    date_str = date_object.strftime('%Y-%m-%d')



    with open(data_input_file, "r") as file_data , open (fields_to_keep_file,"r") as file_fields:

        lines = file_data.readlines()
        if lines[-2].strip() == ",":
            del lines[-2]

        tickers = json.loads("".join(lines))

        fields_to_keep = [line.strip() for line in file_fields]
        ticker_uploaded=0
        ticker_count=0
        for ticker in tickers[:]:
            ticker_count+=1
            if 'symbol' in ticker:
                logger.debug(f'Processing ticker {ticker["symbol"]}')
                ticker_fixed=fix_ticker_values(ticker, fields_to_keep,('forwardPE', 'trailingPE', 'priceToSalesTrailing12Months', 'trailingAnnualDividendYield','lastDividendValue'),logger)
                # if ticker['symbol']=='BKAAF':
                #
                #     logger.info(f' Fixed ticker {ticker_fixed}')
                #     logger.info(f' Fixed attr {ticker_fixed["trailingAnnualDividendYield"]}')
                #     logger.info(f'>>>> {ticker_count}')


                status=upload_ticker_to_DB(ticker_fixed,fields_to_keep,date_str,mycursor)
                logger.debug(f'Ticker {ticker["symbol"]} uploaded {status}')
                mydb.commit()
                ticker_uploaded+=1
        end_time = datetime.now()
        runtime = end_time - start_time
        logger.info(f"End time: {end_time.strftime('%Y-%m-%d %H:%M:%S')}")
        logger.info(f"Total runtime: {runtime}")
        logger.info(f'Total number of tickers uploaded {ticker_uploaded}')
        logger.info(f'File uploaded {data_input_file}')
    mydb.close()
# RUN MAIN PROGRAM
if __name__ == "__main__":
    main()