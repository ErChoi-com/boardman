/*
 * The ADC through ST's own HAL (stm32g4xx_hal_driver, unmodified): the sequence an application writes.
 * Results go to RESULTS (word layout below); the harness feeds channel 1 = 0.5 V, 2 = 1.5 V, 3 = 2.5 V.
 *   0 0xC0DE0001 once main starts      1 HAL_Init status          2 calibration status
 *   3 the calibration factor           4..6 polled ranks 1..3     7..9 their PollForConversion status
 *   10 HAL_ADC_Start_DMA status        11..13 the DMA buffer      14 1 when the DMA counter reached 0
 *   15 HAL_ADC_Stop_DMA status         16 HAL_ADC state at the end 17 0xD0E0 at the end
 *   18 HAL_ADC_Start status (polled)   19 the HAL error code after the polled reads
 */
#include "stm32g4xx_hal.h"

#define RESULTS ((volatile uint32_t *)0x20002000u)

ADC_HandleTypeDef hadc1;
DMA_HandleTypeDef hdma;
static volatile uint16_t buf[3];

void SysTick_Handler(void) { HAL_IncTick(); }

void HAL_ADC_MspInit(ADC_HandleTypeDef *h)
{
    GPIO_InitTypeDef g = {0};
    (void)h;
    __HAL_RCC_ADC12_CLK_ENABLE();
    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_DMAMUX1_CLK_ENABLE();
    __HAL_RCC_DMA1_CLK_ENABLE();
    g.Pin = GPIO_PIN_0 | GPIO_PIN_1 | GPIO_PIN_2;          /* ADC1_IN1..IN3 */
    g.Mode = GPIO_MODE_ANALOG;
    g.Pull = GPIO_NOPULL;
    HAL_GPIO_Init(GPIOA, &g);
    hdma.Instance = DMA1_Channel1;
    hdma.Init.Request = DMA_REQUEST_ADC1;
    hdma.Init.Direction = DMA_PERIPH_TO_MEMORY;
    hdma.Init.PeriphInc = DMA_PINC_DISABLE;
    hdma.Init.MemInc = DMA_MINC_ENABLE;
    hdma.Init.PeriphDataAlignment = DMA_PDATAALIGN_HALFWORD;
    hdma.Init.MemDataAlignment = DMA_MDATAALIGN_HALFWORD;
    hdma.Init.Mode = DMA_NORMAL;
    hdma.Init.Priority = DMA_PRIORITY_HIGH;
    HAL_DMA_Init(&hdma);
    __HAL_LINKDMA(&hadc1, DMA_Handle, hdma);
}

int main(void)
{
    ADC_ChannelConfTypeDef c = {0};
    static const uint32_t ch[3] = {ADC_CHANNEL_1, ADC_CHANNEL_2, ADC_CHANNEL_3};
    static const uint32_t rank[3] = {ADC_REGULAR_RANK_1, ADC_REGULAR_RANK_2, ADC_REGULAR_RANK_3};
    uint32_t i, t;

    RESULTS[0] = 0xC0DE0001u;
    RESULTS[1] = HAL_Init();

    hadc1.Instance = ADC1;
    hadc1.Init.ClockPrescaler = ADC_CLOCK_SYNC_PCLK_DIV4;
    hadc1.Init.Resolution = ADC_RESOLUTION_12B;
    hadc1.Init.DataAlign = ADC_DATAALIGN_RIGHT;
    hadc1.Init.GainCompensation = 0;
    hadc1.Init.ScanConvMode = ADC_SCAN_ENABLE;
    hadc1.Init.EOCSelection = ADC_EOC_SINGLE_CONV;
    hadc1.Init.LowPowerAutoWait = DISABLE;
    hadc1.Init.ContinuousConvMode = DISABLE;
    hadc1.Init.NbrOfConversion = 3;
    hadc1.Init.DiscontinuousConvMode = DISABLE;
    hadc1.Init.ExternalTrigConv = ADC_SOFTWARE_START;
    hadc1.Init.ExternalTrigConvEdge = ADC_EXTERNALTRIGCONVEDGE_NONE;
    hadc1.Init.DMAContinuousRequests = DISABLE;
    hadc1.Init.Overrun = ADC_OVR_DATA_PRESERVED;
    hadc1.Init.OversamplingMode = DISABLE;
    if(HAL_ADC_Init(&hadc1) != HAL_OK) { RESULTS[17] = 0xBAD00001u; for(;;) {} }
    for(i = 0; i < 3; i++)
    {
        c.Channel = ch[i];
        c.Rank = rank[i];
        c.SamplingTime = ADC_SAMPLETIME_47CYCLES_5;
        c.SingleDiff = ADC_SINGLE_ENDED;
        c.OffsetNumber = ADC_OFFSET_NONE;
        c.Offset = 0;
        if(HAL_ADC_ConfigChannel(&hadc1, &c) != HAL_OK) { RESULTS[17] = 0xBAD00002u; for(;;) {} }
    }

    RESULTS[2] = HAL_ADCEx_Calibration_Start(&hadc1, ADC_SINGLE_ENDED);
    RESULTS[3] = HAL_ADCEx_Calibration_GetValue(&hadc1, ADC_SINGLE_ENDED);

    RESULTS[18] = HAL_ADC_Start(&hadc1);
    for(i = 0; i < 3; i++)
    {
        RESULTS[7 + i] = HAL_ADC_PollForConversion(&hadc1, 10);
        RESULTS[4 + i] = HAL_ADC_GetValue(&hadc1);
    }
    RESULTS[19] = HAL_ADC_GetError(&hadc1);
    HAL_ADC_Stop(&hadc1);

    RESULTS[10] = HAL_ADC_Start_DMA(&hadc1, (uint32_t *)buf, 3);
    for(t = 0; t < 200000u && DMA1_Channel1->CNDTR != 0; t++) {}
    RESULTS[14] = DMA1_Channel1->CNDTR == 0;
    for(i = 0; i < 3; i++) RESULTS[11 + i] = buf[i];
    RESULTS[15] = HAL_ADC_Stop_DMA(&hadc1);
    RESULTS[16] = HAL_ADC_GetState(&hadc1);
    RESULTS[17] = 0xD0E0u;
    for(;;) {}
}
